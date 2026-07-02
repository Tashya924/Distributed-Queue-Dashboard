from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict
from schemas.worker import WorkerRead


class TaskBase(BaseModel):
    type: str = "default"
    payload: dict[str, Any]
    result: dict[str, Any] | None = None
    error: str | None = None
    task_key: str | None = None
    status: str = "pending"
    progress: int = 0
    execution_time_sec: float | None = None
    retries: int = 0
    worker_id: int | None = None
    started_at: datetime | None = None
    next_retry_at: datetime | None = None


class TaskCreate(TaskBase):
    dependency_ids: list[int] | None = None


class TaskUpdate(BaseModel):
    type: str | None = None
    payload: dict[str, Any] | None = None
    result: dict[str, Any] | None = None
    error: str | None = None
    task_key: str | None = None
    status: str | None = None
    progress: int | None = None
    execution_time_sec: float | None = None
    retries: int | None = None
    worker_id: int | None = None
    started_at: datetime | None = None
    next_retry_at: datetime | None = None


class TaskStatusUpdate(BaseModel):
    status: str


class TaskRead(TaskBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    updated_at: datetime
    worker: WorkerRead | None = None


class TaskDependencyStatusRead(BaseModel):
    task_id: int
    status: str


class TaskDetailRead(TaskRead):
    dependencies: list[TaskDependencyStatusRead] = []
