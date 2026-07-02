from sqlalchemy import func, select
from sqlalchemy.orm import Session

from db.redis import get_redis_client
from models.task import Task
from models.worker import Worker
from services.redis_service import DEAD_LETTER_KEY


def _count_by_status(db: Session, normalized_status: str) -> int:
    return int(
        db.execute(
            select(func.count())
            .select_from(Task)
            .where(func.lower(Task.status) == normalized_status)
        ).scalar_one()
    )


def get_metrics(db: Session) -> dict:
    workers_tasks = db.execute(
        select(Worker.id, Worker.name, func.count(Task.id))
        .select_from(Worker)
        .outerjoin(Task, Task.worker_id == Worker.id)
        .group_by(Worker.id, Worker.name)
        .order_by(Worker.id.asc())
    ).all()

    dead_letter_count = 0
    try:
        dead_letter_count = int(get_redis_client().llen(DEAD_LETTER_KEY))
    except Exception:
        dead_letter_count = 0

    pending_count = 0
    try:
        from services.redis_service import QUEUE_KEY
        pending_count = int(get_redis_client().llen(QUEUE_KEY))
    except Exception:
        pending_count = 0

    return {
        "pending": pending_count,
        "running": _count_by_status(db, "running"),
        "success": _count_by_status(db, "success"),
        "retry": _count_by_status(db, "retry_pending"),
        "failed": _count_by_status(db, "failed"),
        "dead_letter": dead_letter_count,
        "workers.tasks": [
            {
                "worker_id": row[0],
                "worker_name": row[1],
                "count": int(row[2]),
            }
            for row in workers_tasks
        ],
    }
