import pytest
from sqlalchemy.orm import Session, sessionmaker

from schemas.task import TaskCreate
from services import task_service


def test_create_task_is_idempotent_on_unique_task_key(
    db_session: Session,
    session_factory: sessionmaker[Session],
) -> None:
    payload = TaskCreate(payload={"job": "demo"}, task_key="unique-key-1")

    created_task, should_enqueue = task_service.create_task(db=db_session, payload=payload)

    assert created_task.task_key == "unique-key-1"
    assert should_enqueue is True

    with session_factory() as another_session:
        with pytest.raises(task_service.DuplicateTaskKeyError):
            task_service.create_task(db=another_session, payload=payload)
