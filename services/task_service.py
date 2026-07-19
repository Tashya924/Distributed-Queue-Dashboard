from datetime import datetime, timezone
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased, joinedload
from sqlalchemy.orm import Session

from models.task_dependency import TaskDependency
from models.task import Task
from schemas.task import TaskCreate, TaskDependencyStatusRead, TaskDetailRead

COMPLETED_STATUSES = {"SUCCESS", "COMPLETED", "completed"}


class DuplicateTaskKeyError(Exception):
    pass


def create_task(db: Session, payload: TaskCreate) -> tuple[Task, bool]:
    payload_data = payload.model_dump()
    dependency_ids = list(dict.fromkeys(payload_data.pop("dependency_ids", []) or []))
    should_enqueue = True
    
    # Check if scheduled for the future
    is_scheduled = False
    scheduled_time_str = payload_data.get("payload", {}).get("_meta", {}).get("scheduled_time")
    if scheduled_time_str:
        try:
            # Datetime string from input type datetime-local (e.g. 2026-07-02T12:00)
            # Remove Z if it exists for simpler parsing, or just parse fromisoformat
            scheduled_time = datetime.fromisoformat(scheduled_time_str.replace("Z", "+00:00"))
            if not scheduled_time.tzinfo:
                scheduled_time = scheduled_time.replace(tzinfo=timezone.utc)
            if scheduled_time > datetime.now(timezone.utc):
                is_scheduled = True
        except ValueError:
            pass

    try:
        with db.begin():
            if dependency_ids:
                existing_dependency_ids = set(
                    db.execute(select(Task.id).where(Task.id.in_(dependency_ids))).scalars().all()
                )
                missing_dependency_ids = [
                    dependency_id
                    for dependency_id in dependency_ids
                    if dependency_id not in existing_dependency_ids
                ]
                if missing_dependency_ids:
                    missing = ", ".join(str(task_id) for task_id in missing_dependency_ids)
                    raise ValueError(f"Dependencies not found: {missing}")

            task = Task(
                type=payload_data["type"],
                payload=payload_data["payload"],
                task_key=payload_data["task_key"],
                status="SCHEDULED" if is_scheduled else payload_data["status"],
                retries=payload_data["retries"],
                worker_id=payload_data["worker_id"],
                started_at=payload_data["started_at"],
                next_retry_at=payload_data["next_retry_at"],
            )
            db.add(task)
            db.flush()

            for dependency_id in dependency_ids:
                db.add(TaskDependency(task_id=task.id, depends_on_task_id=dependency_id))

            if dependency_ids:
                incomplete_dependencies = db.execute(
                    select(func.count())
                    .select_from(Task)
                    .where(Task.id.in_(dependency_ids), ~Task.status.in_(COMPLETED_STATUSES))
                ).scalar_one()
                if incomplete_dependencies > 0:
                    should_enqueue = False
            
            if is_scheduled:
                should_enqueue = False

    except IntegrityError as exc:
        if payload_data.get("task_key") is not None:
            raise DuplicateTaskKeyError(
                f"Task with task_key '{payload_data['task_key']}' already exists"
            ) from exc
        raise

    db.refresh(task)
    return task, should_enqueue


def get_task(db: Session, task_id: int) -> Task | None:
    statement = select(Task).options(joinedload(Task.worker)).where(Task.id == task_id)
    return db.execute(statement).scalar_one_or_none()


def list_tasks(db: Session) -> list[Task]:
    statement = select(Task).options(joinedload(Task.worker)).order_by(Task.created_at.desc(), Task.id.desc())
    return list(db.execute(statement).scalars().all())


def get_task_details(db: Session, task_id: int) -> TaskDetailRead | None:
    task = get_task(db=db, task_id=task_id)
    if task is None:
        return None

    dependency_task = aliased(Task)
    dependency_rows = db.execute(
        select(TaskDependency.depends_on_task_id, dependency_task.status)
        .join(dependency_task, dependency_task.id == TaskDependency.depends_on_task_id)
        .where(TaskDependency.task_id == task_id)
        .order_by(TaskDependency.depends_on_task_id.asc())
    ).all()

    return TaskDetailRead(
        id=task.id,
        type=task.type,
        payload=task.payload,
        task_key=task.task_key,
        status=task.status,
        retries=task.retries,
        worker_id=task.worker_id,
        worker=task.worker,
        started_at=task.started_at,
        next_retry_at=task.next_retry_at,
        created_at=task.created_at,
        updated_at=task.updated_at,
        dependencies=[
            TaskDependencyStatusRead(task_id=row[0], status=row[1]) for row in dependency_rows
        ],
    )


def list_pending_tasks(db: Session, limit: int = 10) -> list[Task]:
    statement = (
        select(Task)
        .where(Task.status == "pending")
        .order_by(Task.created_at.asc())
        .limit(limit)
    )
    return list(db.execute(statement).scalars().all())


def update_task_status(db: Session, task: Task, status: str) -> Task:
    task.status = status
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


def requeue_task(db: Session, task_id: int) -> Task:
    task = get_task(db=db, task_id=task_id)
    if task is None:
        raise ValueError("Task not found")
    if task.status.upper() != "FAILED":
        raise ValueError("Only failed/dead-letter tasks can be requeued")

    task.status = "PENDING"
    task.retries = 0
    task.worker_id = None
    task.error = None
    task.next_retry_at = None
    task.started_at = None

    db.add(task)
    db.commit()
    db.refresh(task)
    return task
