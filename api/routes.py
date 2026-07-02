from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from db.redis import get_redis_client
from db.session import get_db
from schemas.task import TaskCreate, TaskDetailRead, TaskRead, TaskStatusUpdate
from schemas.worker import WorkerRead, WorkerDetailRead
from schemas.activity_log import ActivityLogRead
from services.redis_service import enqueue
from services import metrics_service, task_service, worker_service, activity_service

router = APIRouter()


@router.get("/health")
def health_check(db: Session = Depends(get_db)) -> dict:
    db_status = "ok"
    redis_status = "ok"

    try:
        db.execute(text("SELECT 1"))
    except Exception:
        db_status = "unavailable"

    try:
        get_redis_client().ping()
    except Exception:
        redis_status = "unavailable"

    return {
        "status": "ok",
        "services": {
            "postgresql": db_status,
            "redis": redis_status,
        },
    }


@router.post("/tasks", response_model=TaskRead, status_code=201)
def create_task(payload: TaskCreate, db: Session = Depends(get_db)) -> TaskRead:
    try:
        task, should_enqueue = task_service.create_task(db=db, payload=payload)
    except task_service.DuplicateTaskKeyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        activity_service.log_event(db=db, event_type="created", task_id=task.id)
    except Exception:
        pass

    if should_enqueue:
        try:
            priority = task.payload.get("_meta", {}).get("priority", "normal")
            enqueue(task.id, priority=priority)
            activity_service.log_event(db=db, event_type="queued", task_id=task.id)
        except Exception:
            pass

    return task


@router.get("/tasks", response_model=list[TaskRead])
def list_tasks(db: Session = Depends(get_db)) -> list[TaskRead]:
    return task_service.list_tasks(db=db)


@router.get("/workers", response_model=list[WorkerRead])
def list_workers(db: Session = Depends(get_db)) -> list[WorkerRead]:
    return worker_service.list_workers(db=db)


@router.get("/workers/details", response_model=list[WorkerDetailRead])
def list_worker_details(db: Session = Depends(get_db)) -> list[WorkerDetailRead]:
    return worker_service.get_worker_details(db=db)


@router.get("/metrics")
def get_metrics(db: Session = Depends(get_db)) -> dict:
    return metrics_service.get_metrics(db=db)


@router.get("/activities", response_model=list[ActivityLogRead])
def list_activities(db: Session = Depends(get_db)) -> list[ActivityLogRead]:
    return activity_service.get_recent_activities(db=db)


@router.get("/tasks/{task_id}", response_model=TaskDetailRead)
def get_task(task_id: int, db: Session = Depends(get_db)) -> TaskDetailRead:
    task = task_service.get_task_details(db=db, task_id=task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@router.patch("/tasks/{task_id}/status", response_model=TaskRead)
def patch_task_status(
    task_id: int,
    payload: TaskStatusUpdate,
    db: Session = Depends(get_db),
) -> TaskRead:
    task = task_service.get_task(db=db, task_id=task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")

    updated = task_service.update_task_status(db=db, task=task, status=payload.status)
    return updated


@router.post("/tasks/{task_id}/requeue", response_model=TaskRead)
def requeue_task(task_id: int, db: Session = Depends(get_db)) -> TaskRead:
    try:
        task = task_service.requeue_task(db=db, task_id=task_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    from services.redis_service import remove_dead_letter
    remove_dead_letter(task.id)
    priority = task.payload.get("_meta", {}).get("priority", "normal")
    enqueue(task.id, priority=priority)
    activity_service.log_event(db=db, event_type="queued", task_id=task.id)

    return task
