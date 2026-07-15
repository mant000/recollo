from datetime import datetime

from pydantic import BaseModel
from pydantic import ConfigDict


class TaskSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    task_type: str
    status: str
    priority: int
    file_id: str | None
    user_id: str | None
    payload: dict | None
    result: dict | None
    progress: int
    error_code: str | None
    error_message: str | None
    retry_count: int
    max_retries: int
    locked_by: str | None
    locked_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    updated_at: datetime


class TaskListResponse(BaseModel):
    items: list[TaskSummary]
    total: int


class TaskRetryResponse(BaseModel):
    task_id: str

