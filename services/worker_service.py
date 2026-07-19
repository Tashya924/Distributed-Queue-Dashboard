from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from models.activity_log import ActivityLog
from models.task import Task
from models.worker import Worker
from schemas.worker import WorkerDetailRead


def list_workers(db: Session) -> list[Worker]:
    statement = select(Worker).order_by(Worker.id.asc())
    return list(db.execute(statement).scalars().all())


def get_worker_details(db: Session) -> list[WorkerDetailRead]:
    """Return enriched worker data with stats computed from tasks and activity logs."""
    workers = list_workers(db)
    if not workers:
        return []

    worker_ids = [w.id for w in workers]

    # Current running tasks per worker
    running_tasks = db.execute(
        select(Task.worker_id, Task.id, Task.type)
        .where(Task.worker_id.in_(worker_ids), Task.status == "RUNNING")
    ).all()
    running_map: dict[int, tuple[int, str]] = {}
    for wid, tid, ttype in running_tasks:
        running_map[wid] = (tid, ttype)

    # Completed count per worker
    completed_counts = dict(db.execute(
        select(Task.worker_id, func.count())
        .where(Task.worker_id.in_(worker_ids), Task.status == "SUCCESS")
        .group_by(Task.worker_id)
    ).all())

    # Failed count per worker
    failed_counts = dict(db.execute(
        select(Task.worker_id, func.count())
        .where(Task.worker_id.in_(worker_ids), Task.status == "FAILED")
        .group_by(Task.worker_id)
    ).all())

    # First-seen timestamp (earliest activity log for worker_online)
    first_seen_rows = db.execute(
        select(ActivityLog.worker_id, func.min(ActivityLog.timestamp))
        .where(
            ActivityLog.worker_id.in_(worker_ids),
            ActivityLog.event_type == "worker_online",
        )
        .group_by(ActivityLog.worker_id)
    ).all()
    first_seen_map: dict[int, datetime] = {wid: ts for wid, ts in first_seen_rows}

    now = datetime.now(timezone.utc)
    results: list[WorkerDetailRead] = []

    for worker in workers:
        wid = worker.id
        completed = completed_counts.get(wid, 0)
        failed = failed_counts.get(wid, 0)
        first_seen = first_seen_map.get(wid)
        running = running_map.get(wid)
        busy = running is not None

        uptime_seconds: float | None = None
        utilization: float = 0.0
        if first_seen is not None:
            uptime_seconds = (now - first_seen).total_seconds()
            total_tasks = completed + failed
            if uptime_seconds > 0 and total_tasks > 0:
                # Rough utilization: avg 1s per task / uptime
                utilization = min(round(total_tasks / uptime_seconds * 100, 1), 100.0)

        results.append(WorkerDetailRead(
            id=wid,
            name=worker.name,
            status=worker.status,
            last_heartbeat=worker.last_heartbeat,
            busy=busy,
            current_task_id=running[0] if running else None,
            current_task_type=running[1] if running else None,
            completed_tasks=completed,
            failed_tasks=failed,
            first_seen=first_seen,
            uptime_seconds=uptime_seconds,
            utilization_percent=utilization,
        ))

    return results
