from __future__ import annotations

import time
from types import SimpleNamespace

from app.core.config import Settings
from app.workers.service import TaskWorker


class FakeSession:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0

    def __enter__(self) -> "FakeSession":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        return None

    def get_bind(self) -> str:
        return "fake-bind"

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1


def test_task_worker_consumes_queued_tasks(monkeypatch) -> None:
    calls: list[str] = []
    task = SimpleNamespace(id="task-1", task_type="parse", status="succeeded", result={})

    def fake_run_next_task(db, *, settings, worker_id):
        if not calls:
            calls.append(worker_id)
            return task
        return None

    monkeypatch.setattr("app.workers.service.run_next_task", fake_run_next_task)
    worker = TaskWorker(
        settings=Settings(task_worker_poll_interval_seconds=0.01),
        session_factory=FakeSession,
        poll_interval_seconds=0.01,
        worker_id="test-worker",
    )
    worker.start()
    deadline = time.monotonic() + 1
    while not calls and time.monotonic() < deadline:
        time.sleep(0.01)
    worker.stop()

    assert calls == ["test-worker"]
    assert worker.is_running is False
