from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from models.activity_log import ActivityLog


def log_event(
    db: Session,
    event_type: str,
    task_id: int | None = None,
    worker_id: int | None = None,
    details: dict[str, Any] | None = None,
) -> ActivityLog:
    log = ActivityLog(
        event_type=event_type,
        task_id=task_id,
        worker_id=worker_id,
        details=details,
    )
    db.add(log)
    db.commit()
    db.refresh(log)
    return log


def get_recent_activities(db: Session, limit: int = 50) -> list[ActivityLog]:
    statement = select(ActivityLog).order_by(ActivityLog.timestamp.desc()).limit(limit)
    return list(db.execute(statement).scalars().all())
