from datetime import datetime, timezone, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from models.task import Task
from models.worker import Worker
from workers import worker


def test_recover_dead_workers_and_requeue_running_tasks(
    db_session: Session,
    monkeypatch,
) -> None:
    active_worker = Worker(name="active", status="ONLINE", last_heartbeat=datetime.now(timezone.utc))
    stale_worker = Worker(
        name="stale",
        status="ONLINE",
        last_heartbeat=datetime.now(timezone.utc) - timedelta(seconds=worker.STALE_HEARTBEAT_SECONDS + 1),
    )
    db_session.add_all([active_worker, stale_worker])
    db_session.commit()
    db_session.refresh(active_worker)
    db_session.refresh(stale_worker)

    running_task = Task(type="demo", payload={"work": True}, status="RUNNING", worker_id=stale_worker.id)
    db_session.add(running_task)
    db_session.commit()
    db_session.refresh(running_task)

    requeued_ids: list[int] = []
    monkeypatch.setattr(worker, "enqueue", lambda task_id: requeued_ids.append(task_id) or 1)

    worker.recover_stale_workers(db=db_session, current_worker_id=active_worker.id)

    updated_worker = db_session.execute(select(Worker).where(Worker.id == stale_worker.id)).scalar_one()
    updated_task = db_session.execute(select(Task).where(Task.id == running_task.id)).scalar_one()

    assert updated_worker.status == "DEAD"
    assert updated_task.status == "PENDING"
    assert updated_task.worker_id is None
    assert updated_task.started_at is None
    assert requeued_ids == [running_task.id]
