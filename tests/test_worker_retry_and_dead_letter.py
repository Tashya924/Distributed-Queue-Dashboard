from datetime import datetime, timezone, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from models.task import Task
from workers import worker


def test_retry_with_exponential_backoff(
    db_session: Session,
    session_factory: sessionmaker[Session],
    monkeypatch,
) -> None:
    task = Task(type="demo", payload={"x": 1}, status="PENDING", retries=0)
    db_session.add(task)
    db_session.commit()
    db_session.refresh(task)

    monkeypatch.setattr(worker, "SessionLocal", session_factory)
    monkeypatch.setattr(worker, "dequeue", lambda: task.id)
    monkeypatch.setattr(worker, "execute_task_work", lambda db, task: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(worker, "dead_letter", lambda _: 1)

    before = datetime.now(timezone.utc)
    processed = worker.process_next_task(worker_id=1)

    assert processed is True

    with session_factory() as verification_session:
        updated_task = verification_session.execute(
            select(Task).where(Task.id == task.id)
        ).scalar_one()
    assert updated_task.status == worker.RETRY_STATUS
    assert updated_task.retries == 1
    assert updated_task.next_retry_at is not None
    assert updated_task.next_retry_at >= before + timedelta(seconds=4)


def test_mark_failed_and_send_to_dead_letter_after_max_retries(
    db_session: Session,
    session_factory: sessionmaker[Session],
    monkeypatch,
) -> None:
    task = Task(
        type="demo",
        payload={"x": 1},
        status="PENDING",
        retries=len(worker.BACKOFF_SCHEDULE_SECONDS),
    )
    db_session.add(task)
    db_session.commit()
    db_session.refresh(task)

    dead_letter_ids: list[int] = []
    monkeypatch.setattr(worker, "SessionLocal", session_factory)
    monkeypatch.setattr(worker, "dequeue", lambda: task.id)
    monkeypatch.setattr(worker, "execute_task_work", lambda db, task: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(worker, "dead_letter", lambda task_id: dead_letter_ids.append(task_id) or 1)

    processed = worker.process_next_task(worker_id=1)

    assert processed is True

    with session_factory() as verification_session:
        updated_task = verification_session.execute(
            select(Task).where(Task.id == task.id)
        ).scalar_one()
    assert updated_task.status == "FAILED"
    assert updated_task.retries == len(worker.BACKOFF_SCHEDULE_SECONDS) + 1
    assert updated_task.next_retry_at is None
    assert dead_letter_ids == [task.id]
