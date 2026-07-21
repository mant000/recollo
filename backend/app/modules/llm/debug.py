from __future__ import annotations

import json
import re
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.core.config import Settings


def write_llm_debug_artifact(
    settings: Settings,
    *,
    task_id: str | None,
    stage: str,
    direction: str,
    payload: dict[str, Any],
) -> dict[str, Any] | None:
    if not bool(getattr(settings, "debug_llm_io_enabled", False)):
        return None

    created_at = datetime.now(timezone.utc)
    base_dir = Path(settings.debug_llm_io_dir) if settings.debug_llm_io_dir else Path(settings.data_dir) / "debug" / "llm_io"
    task_dir = base_dir / f"task-{task_id or 'none'}"
    task_dir.mkdir(parents=True, exist_ok=True)

    safe_stage = safe_filename(stage)
    safe_direction = safe_filename(direction)
    filename = f"{created_at.strftime('%Y%m%dT%H%M%S%fZ')}_{safe_stage}_{safe_direction}_{uuid4().hex[:8]}.json"
    path = task_dir / filename
    content = {
        "created_at": created_at.isoformat(),
        "task_id": task_id,
        "stage": stage,
        "direction": direction,
        **payload,
    }
    path.write_text(json.dumps(content, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return {
        "stage": stage,
        "direction": direction,
        "path": str(path),
        "created_at": created_at.isoformat(),
    }


def append_task_debug_artifacts(db, task, artifacts: list[dict[str, Any] | None] | dict[str, Any] | None) -> None:
    if not artifacts:
        return
    items = artifacts if isinstance(artifacts, list) else [artifacts]
    clean_items = [item for item in items if isinstance(item, dict) and item.get("path")]
    if not clean_items:
        return
    current = task.result if isinstance(task.result, dict) else {}
    existing = current.get("debug_artifacts") if isinstance(current.get("debug_artifacts"), list) else []
    task.result = {
        **current,
        "debug_artifacts": [*existing, *clean_items],
    }
    db.flush()


def safe_filename(value: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", value.strip())
    return safe.strip("._")[:80] or "artifact"
