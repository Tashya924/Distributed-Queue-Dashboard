from datetime import datetime, timezone

from sqlalchemy.orm import Session, sessionmaker

from models.task import Task
from models.task_dependency import TaskDependency
from workers import worker


def test_task_requeued_when_dependencies_not_completed(
    db_session: Session,
    session_factory: sessionmaker[Session],
    monkeypatch,
) -> None:
    dependency = Task(type="demo", payload={"step": 1}, status="PENDING")
    task = Task(type="demo", payload={"step": 2}, status="PENDING")
    db_session.add_all([dependency, task])
    db_session.commit()
    db_session.refresh(dependency)
    db_session.refresh(task)

    db_session.add(TaskDependency(task_id=task.id, depends_on_task_id=dependency.id))
    db_session.commit()

    requeued_ids: list[int] = []
    monkeypatch.setattr(worker, "SessionLocal", session_factory)
    monkeypatch.setattr(worker, "dequeue", lambda: task.id)
    monkeypatch.setattr(worker, "enqueue", lambda task_id, priority=None: requeued_ids.append(task_id) or 1)

    processed = worker.process_next_task(worker_id=1)

    assert processed is False
    assert requeued_ids == [task.id]


def test_enqueue_ready_dependents_when_dependencies_satisfied(
    db_session: Session,
    monkeypatch,
) -> None:
    completed_parent = Task(
        type="demo",
        payload={"p": 1},
        status="SUCCESS",
        started_at=datetime.now(timezone.utc),
    )
    dependent = Task(type="demo", payload={"child": True}, status="PENDING")
    db_session.add_all([completed_parent, dependent])
    db_session.commit()
    db_session.refresh(completed_parent)
    db_session.refresh(dependent)

    db_session.add(TaskDependency(task_id=dependent.id, depends_on_task_id=completed_parent.id))
    db_session.commit()

    enqueued_ids: list[int] = []
    monkeypatch.setattr(worker, "enqueue", lambda task_id, priority=None: enqueued_ids.append(task_id) or 1)

    worker.enqueue_ready_dependents(db=db_session, completed_task_id=completed_parent.id)

    assert enqueued_ids == [dependent.id]
