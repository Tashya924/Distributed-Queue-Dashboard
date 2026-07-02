from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class WorkerBase(BaseModel):
    name: str
    status: str = "idle"
    last_heartbeat: datetime | None = None


class WorkerCreate(WorkerBase):
    pass


class WorkerUpdate(BaseModel):
    name: str | None = None
    status: str | None = None
    last_heartbeat: datetime | None = None


class WorkerRead(WorkerBase):
    model_config = ConfigDict(from_attributes=True)

    id: int


class WorkerDetailRead(BaseModel):
    """Rich worker view with computed stats for the dashboard."""
    id: int
    name: str
    status: str
    last_heartbeat: datetime | None = None
    busy: bool = False
    current_task_id: int | None = None
    current_task_type: str | None = None
    completed_tasks: int = 0
    failed_tasks: int = 0
    first_seen: datetime | None = None
    uptime_seconds: float | None = None
    utilization_percent: float = 0.0
