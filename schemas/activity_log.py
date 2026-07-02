from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class ActivityLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    event_type: str
    task_id: int | None = None
    worker_id: int | None = None
    details: dict[str, Any] | None = None
    timestamp: datetime
