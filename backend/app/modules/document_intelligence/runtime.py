from __future__ import annotations

import atexit
import logging
import threading
import time
from concurrent.futures import Future
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from typing import Callable

from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.db.session import SessionLocal
from app.modules.folder_scope.models import FolderNode
from app.modules.llm import service as llm_service
from app.modules.llm.models import ModelConfig
from app.modules.users.models import User

logger = logging.getLogger(__name__)

_condition = threading.Condition()
_task_executors: dict[tuple[str, int], ThreadPoolExecutor] = {}
_model_call_semaphores: dict[tuple[str, int], threading.BoundedSemaphore] = {}
_task_futures: set[Future] = set()
_submitted_task_ids: set[str] = set()

_folder_executor: ThreadPoolExecutor | None = None
_folder_futures: set[Future] = set()
_folder_requests: dict[str, tuple[str, Any]] = {}
_scheduled_folder_ids: set[str] = set()
_dirty_folder_ids: set[str] = set()


def document_intelligence_concurrency_limit(*, config: ModelConfig | None, settings: Settings) -> int:
    return _configured_concurrency_limit(is_local=bool(config and config.is_local), settings=settings)


def run_with_document_intelligence_model_limit(
    *,
    config: ModelConfig | None,
    settings: Settings,
    call: Callable[[], Any],
) -> Any:
    category = "local" if config and config.is_local else "cloud"
    limit = document_intelligence_concurrency_limit(config=config, settings=settings)
    key = (category, limit)
    with _condition:
        semaphore = _model_call_semaphores.get(key)
        if semaphore is None:
            semaphore = threading.BoundedSemaphore(limit)
            _model_call_semaphores[key] = semaphore
    with semaphore:
        return call()


def submit_document_intelligence_task(
    task_id: str,
    *,
    settings: Settings,
    worker_id: str | None = None,
    bind: Any = None,
) -> bool:
    serial = database_requires_serial_task_execution(bind)
    with _condition:
        if task_id in _submitted_task_ids:
            return False
        _submitted_task_ids.add(task_id)

    if serial:
        try:
            _run_document_intelligence_task_by_id(task_id, settings, worker_id, bind)
        except Exception:
            logger.exception("Unhandled document intelligence task runtime failure.", extra={"task_id": task_id})
        finally:
            with _condition:
                _submitted_task_ids.discard(task_id)
                _condition.notify_all()
        return True

    is_local = _active_model_is_local(bind=bind)
    executor = _task_executor(is_local=is_local, settings=settings)
    future = executor.submit(_run_document_intelligence_task_by_id, task_id, settings, worker_id, bind)
    _track_task_future(task_id, future)
    return True


def enqueue_folder_document_intelligence_refresh(
    *,
    folder_node_id: str,
    user_id: str,
    bind: Any = None,
) -> bool:
    if not folder_node_id or not user_id:
        return False
    with _condition:
        _folder_requests[folder_node_id] = (user_id, bind)
        if folder_node_id in _scheduled_folder_ids:
            _dirty_folder_ids.add(folder_node_id)
            _condition.notify_all()
            return False
        _scheduled_folder_ids.add(folder_node_id)
        executor = _folder_refresh_executor()
        future = executor.submit(_run_folder_refresh, folder_node_id)
        _folder_futures.add(future)
        future.add_done_callback(lambda completed, folder_id=folder_node_id: _folder_refresh_done(folder_id, completed))
        _condition.notify_all()
    return True


def wait_for_document_intelligence_idle(timeout_seconds: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout_seconds
    with _condition:
        while _task_futures or _folder_futures or _submitted_task_ids or _scheduled_folder_ids:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            _condition.wait(timeout=remaining)
    return True


def shutdown_document_intelligence_runtime(*, wait: bool = True) -> None:
    global _folder_executor
    with _condition:
        executors = list(_task_executors.values())
        folder_executor = _folder_executor
        _task_executors.clear()
        _model_call_semaphores.clear()
        _task_futures.clear()
        _submitted_task_ids.clear()
        _folder_futures.clear()
        _folder_requests.clear()
        _scheduled_folder_ids.clear()
        _dirty_folder_ids.clear()
        _folder_executor = None
        _condition.notify_all()

    for executor in executors:
        executor.shutdown(wait=wait, cancel_futures=not wait)
    if folder_executor:
        folder_executor.shutdown(wait=wait, cancel_futures=not wait)


def _active_model_is_local(*, bind: Any = None) -> bool:
    session_factory = _session_factory(bind)
    try:
        with session_factory() as db:
            config = llm_service.get_active_model_config(db)
            return bool(config and config.is_local)
    except Exception:
        logger.exception("Failed to inspect active model config for document intelligence dispatch.")
        return False


def database_requires_serial_task_execution(bind: Any = None) -> bool:
    dialect = getattr(getattr(bind, "dialect", None), "name", "")
    return dialect == "sqlite"


def _task_executor(*, is_local: bool, settings: Settings, serial: bool = False) -> ThreadPoolExecutor:
    category = "local" if is_local else "cloud"
    limit = 1 if serial else _configured_concurrency_limit(is_local=is_local, settings=settings)
    key = (category, limit)
    with _condition:
        executor = _task_executors.get(key)
        if executor is None:
            executor = ThreadPoolExecutor(max_workers=limit, thread_name_prefix=f"recollo-di-{category}")
            _task_executors[key] = executor
    return executor


def _configured_concurrency_limit(*, is_local: bool, settings: Settings) -> int:
    raw = (
        settings.document_intelligence_local_max_concurrency
        if is_local
        else settings.document_intelligence_cloud_max_concurrency
    )
    return max(int(raw or 1), 1)


def _folder_refresh_executor() -> ThreadPoolExecutor:
    global _folder_executor
    if _folder_executor is None:
        _folder_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="recollo-folder-di")
    return _folder_executor


def _track_task_future(task_id: str, future: Future) -> None:
    with _condition:
        _task_futures.add(future)
        future.add_done_callback(lambda completed, submitted_task_id=task_id: _task_done(submitted_task_id, completed))
        _condition.notify_all()


def _task_done(task_id: str, future: Future) -> None:
    try:
        future.result()
    except Exception:
        logger.exception("Unhandled document intelligence task runtime failure.", extra={"task_id": task_id})
    with _condition:
        _task_futures.discard(future)
        _submitted_task_ids.discard(task_id)
        _condition.notify_all()


def _run_document_intelligence_task_by_id(
    task_id: str,
    settings: Settings,
    worker_id: str | None,
    bind: Any,
) -> None:
    from app.modules.tasks.service import run_task_by_id

    run_task_by_id(
        task_id,
        settings=settings,
        worker_id=f"{worker_id or 'document-intelligence'}-async",
        bind=bind,
        handoff_document_intelligence=False,
    )


def _run_folder_refresh(folder_node_id: str) -> None:
    with _condition:
        request = _folder_requests.get(folder_node_id)
    if not request:
        return
    user_id, bind = request
    session_factory = _session_factory(bind)
    try:
        with session_factory() as db:
            folder = db.get(FolderNode, folder_node_id)
            user = db.get(User, user_id)
            if not folder or not user:
                return
            from app.modules.document_intelligence.service import refresh_folder_document_intelligence_card

            refresh_folder_document_intelligence_card(db, folder=folder, user=user)
            db.commit()
    except Exception:
        logger.exception(
            "Folder document intelligence refresh failed.",
            extra={"folder_node_id": folder_node_id, "user_id": user_id},
        )


def _folder_refresh_done(folder_node_id: str, future: Future) -> None:
    try:
        future.result()
    except Exception:
        logger.exception("Unhandled folder document intelligence refresh runtime failure.")

    with _condition:
        _folder_futures.discard(future)
        should_rerun = folder_node_id in _dirty_folder_ids
        _dirty_folder_ids.discard(folder_node_id)
        _scheduled_folder_ids.discard(folder_node_id)
        request = _folder_requests.get(folder_node_id)
        if not should_rerun:
            _folder_requests.pop(folder_node_id, None)
        _condition.notify_all()

    if should_rerun and request:
        user_id, bind = request
        enqueue_folder_document_intelligence_refresh(folder_node_id=folder_node_id, user_id=user_id, bind=bind)


def _session_factory(bind: Any):
    if bind is None:
        return SessionLocal
    return sessionmaker(autocommit=False, autoflush=False, bind=bind)


atexit.register(shutdown_document_intelligence_runtime)
