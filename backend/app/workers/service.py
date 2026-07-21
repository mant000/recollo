from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from uuid import uuid4

from app.core.config import Settings
from app.db.session import SessionLocal
from app.modules.tasks.service import next_chained_task_id
from app.modules.tasks.service import run_next_task

logger = logging.getLogger(__name__)


class TaskWorker:
    """Continuously drain queued tasks for the API process.

    Upload requests still submit their own tasks for low latency. This worker
    makes the queue durable across reloads and recovers tasks left queued after
    a process interruption.
    """

    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: Callable = SessionLocal,
        poll_interval_seconds: float | None = None,
        worker_id: str | None = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.poll_interval_seconds = max(
            float(poll_interval_seconds or settings.task_worker_poll_interval_seconds),
            0.1,
        )
        self.worker_id = worker_id or f"api-task-worker-{uuid4()}"
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        with self._lock:
            if self.is_running:
                return
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run,
                name="recollo-task-worker",
                daemon=True,
            )
            self._thread.start()
        logger.info(
            "Background task worker started.",
            extra={"worker_id": self.worker_id, "poll_interval_seconds": self.poll_interval_seconds},
        )

    def stop(self, *, wait: bool = True) -> None:
        with self._lock:
            thread = self._thread
            self._stop_event.set()
        if wait and thread and thread is not threading.current_thread():
            thread.join(timeout=max(self.poll_interval_seconds * 4, 5.0))
        with self._lock:
            if self._thread is thread and (not thread or not thread.is_alive()):
                self._thread = None
        logger.info("Background task worker stopped.", extra={"worker_id": self.worker_id})

    def _run(self) -> None:
        while not self._stop_event.is_set():
            wait_seconds = self.poll_interval_seconds
            try:
                processed = self._run_once()
            except Exception:
                logger.exception("Background task worker iteration failed.", extra={"worker_id": self.worker_id})
                processed = False
                wait_seconds = max(
                    float(self.settings.task_worker_error_backoff_seconds),
                    self.poll_interval_seconds,
                )
            if not processed:
                self._stop_event.wait(wait_seconds)

    def _run_once(self) -> bool:
        chained_task_id: str | None = None
        bind = None
        with self.session_factory() as db:
            bind = db.get_bind()
            try:
                task = run_next_task(db, settings=self.settings, worker_id=self.worker_id)
                if not task:
                    db.rollback()
                    return False
                chained_task_id = next_chained_task_id(task)
                db.commit()
                logger.info(
                    "Background task completed.",
                    extra={
                        "worker_id": self.worker_id,
                        "task_id": task.id,
                        "task_type": task.task_type,
                        "status": task.status,
                    },
                )
            except Exception:
                db.rollback()
                raise

        if chained_task_id:
            from app.modules.document_intelligence.runtime import submit_document_intelligence_task

            submit_document_intelligence_task(
                chained_task_id,
                settings=self.settings,
                worker_id=self.worker_id,
                bind=bind,
            )
        return True


__all__ = ["TaskWorker"]
