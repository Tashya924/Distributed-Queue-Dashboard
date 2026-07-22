import logging
import os
import socket
import time
import threading
import random
import concurrent.futures
from datetime import datetime, timezone, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

import models  # noqa: F401
from db.redis import get_redis_client
from db.session import Base, SessionLocal, engine
from db.session import SessionLocal
from models.task import Task
from models.task_dependency import TaskDependency
from models.worker import Worker
from services.redis_service import dead_letter, dequeue, enqueue
from services import activity_service

COMPLETED_STATUSES = {"SUCCESS", "COMPLETED", "completed"}
PENDING_STATUSES = {"PENDING", "pending"}
RETRY_STATUS = "RETRY_PENDING"
BACKOFF_SCHEDULE_SECONDS = (5, 15, 45)
STALE_HEARTBEAT_SECONDS = 30
RUNNING_TASK_TIMEOUT_SECONDS = 120

logger = logging.getLogger(__name__)


def register_worker(db: Session, worker_name: str) -> Worker:
    worker = db.execute(select(Worker).where(Worker.name == worker_name)).scalar_one_or_none()
    if worker is None:
        worker = Worker(name=worker_name, status="ONLINE", last_heartbeat=datetime.now(timezone.utc))
        db.add(worker)
        db.commit()
        db.refresh(worker)
        activity_service.log_event(db=db, event_type="worker_online", worker_id=worker.id)
        return worker

    worker.status = "ONLINE"
    worker.last_heartbeat = datetime.now(timezone.utc)
    db.add(worker)
    db.commit()
    db.refresh(worker)
    return worker


def send_heartbeat(db: Session, worker_id: int) -> None:
    worker = db.execute(select(Worker).where(Worker.id == worker_id)).scalar_one_or_none()
    if worker is None:
        return
    worker.last_heartbeat = datetime.now(timezone.utc)
    worker.status = "ONLINE"
    db.add(worker)
    db.commit()


def dependencies_completed(db: Session, task_id: int) -> bool:
    dependency_ids = db.execute(
        select(TaskDependency.depends_on_task_id).where(TaskDependency.task_id == task_id)
    ).scalars().all()

    if not dependency_ids:
        return True

    incomplete_count = db.execute(
        select(Task.id)
        .where(Task.id.in_(dependency_ids), ~Task.status.in_(COMPLETED_STATUSES))
    ).scalars().first()
    return incomplete_count is None


def execute_task_work(db: Session, task: Task) -> None:
    task_type = task.type
    payload = task.payload or {}
    
    # Generic realistic job types and their base execution times
    job_simulations = {
        "email": {"base_duration": 2, "variance": 1},
        "image_resize": {"base_duration": 4, "variance": 2},
        "pdf_processing": {"base_duration": 7, "variance": 3},
        "data_import": {"base_duration": 10, "variance": 4},
        "report_generation": {"base_duration": 15, "variance": 3},
        "video_transcoding": {"base_duration": 20, "variance": 5},
    }

    if task_type in job_simulations:
        sim = job_simulations[task_type]
        # Allow payload to override duration for testing
        duration = float(payload.get("duration_seconds", sim["base_duration"] + random.uniform(-sim["variance"], sim["variance"])))
    else:
        # Fallback to generic process or sleep
        duration = float(payload.get("duration_seconds", 5))

    logger.info("Executing generic job '%s' for %.1fs", task_type, duration)

    # Calculate intervals for progress updates
    # We update the progress ~every 1 second to avoid hammering the DB too much,
    # but enough to show live progress in the UI.
    update_interval = 1.0
    steps = max(1, int(duration / update_interval))
    actual_interval = duration / steps

    for step in range(1, steps + 1):
        time.sleep(actual_interval)
        progress = int((step / steps) * 100)
        task.progress = progress
        db.add(task)
        db.commit()

    task.progress = 100
    task.execution_time_sec = duration
    task.result = {
        "job_type": task_type,
        "status": "completed",
        "duration_seconds": round(duration, 2),
        "details": f"Processed payload: {list(payload.keys())}"
    }


def initialize_worker_runtime() -> None:
    # Ensure worker can run independently from API startup.
    Base.metadata.create_all(bind=engine)
    get_redis_client().ping()


def enqueue_due_retries(db: Session) -> None:
    now = datetime.now(timezone.utc)
    due_tasks = db.execute(
        select(Task).where(Task.status == RETRY_STATUS, Task.next_retry_at <= now).with_for_update(skip_locked=True)
    ).scalars().all()

    for task in due_tasks:
        task.status = "PENDING"
        task.next_retry_at = None
        db.add(task)
        enqueue(task.id)
        activity_service.log_event(db=db, event_type="queued", task_id=task.id)

    if due_tasks:
        db.commit()


def enqueue_scheduled_tasks(db: Session) -> None:
    now = datetime.now(timezone.utc)
    # Find SCHEDULED tasks where scheduled_time <= now
    scheduled_tasks = db.execute(
        select(Task).where(Task.status == "SCHEDULED").with_for_update(skip_locked=True)
    ).scalars().all()

    due_tasks = []
    for task in scheduled_tasks:
        scheduled_time_str = task.payload.get("_meta", {}).get("scheduled_time")
        if scheduled_time_str:
            try:
                scheduled_time = datetime.fromisoformat(scheduled_time_str.replace("Z", "+00:00"))
                if not scheduled_time.tzinfo:
                    scheduled_time = scheduled_time.replace(tzinfo=timezone.utc)
                if scheduled_time <= now:
                    due_tasks.append(task)
            except ValueError:
                # If invalid date, just enqueue it now
                due_tasks.append(task)
        else:
            due_tasks.append(task)

    for task in due_tasks:
        task.status = "PENDING"
        db.add(task)
        priority = task.payload.get("_meta", {}).get("priority", "normal")
        enqueue(task.id, priority=priority)
        activity_service.log_event(db=db, event_type="queued", task_id=task.id)

    if due_tasks:
        db.commit()


def recover_stale_workers(db: Session, current_worker_id: int) -> None:
    stale_before = datetime.now(timezone.utc) - timedelta(seconds=STALE_HEARTBEAT_SECONDS)
    stale_workers = db.execute(
        select(Worker).where(
            Worker.id != current_worker_id,
            Worker.status == "ONLINE",
            Worker.last_heartbeat < stale_before,
        ).with_for_update(skip_locked=True)
    ).scalars().all()

    if not stale_workers:
        return

    stale_worker_ids = [worker.id for worker in stale_workers]
    for worker in stale_workers:
        worker.status = "DEAD"
        db.add(worker)

    running_tasks = db.execute(
        select(Task).where(Task.worker_id.in_(stale_worker_ids), Task.status == "RUNNING")
    ).scalars().all()

    for task in running_tasks:
        task.status = "PENDING"
        task.worker_id = None
        task.started_at = None
        db.add(task)

    db.commit()

    for task in running_tasks:
        enqueue(task.id)
        activity_service.log_event(db=db, event_type="queued", task_id=task.id)


def recover_timed_out_running_tasks(db: Session) -> None:
    now = datetime.now(timezone.utc)
    # Fetch all running tasks to check timeouts dynamically
    running_tasks = db.execute(
        select(Task).where(Task.status == "RUNNING")
    ).scalars().all()
    
    if not running_tasks:
        return
        
    timed_out_ids = []
    for task in running_tasks:
        if not task.started_at:
            continue
            
        timeout_str = task.payload.get("_meta", {}).get("timeout")
        timeout_sec = RUNNING_TASK_TIMEOUT_SECONDS
        if timeout_str:
            try:
                # Parse HH:MM:SS
                parts = timeout_str.split(":")
                if len(parts) == 3:
                    timeout_sec = int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
            except ValueError:
                pass
                
        if (now - task.started_at).total_seconds() > timeout_sec:
            timed_out_ids.append(task.id)
            
    if not timed_out_ids:
        return
        
    # Now lock only the timed out tasks
    timed_out_tasks = db.execute(
        select(Task).where(Task.id.in_(timed_out_ids)).with_for_update(skip_locked=True)
    ).scalars().all()
    
    requeue_tasks = []
    fail_ids: list[int] = []

    for task in timed_out_tasks:
        task.retries += 1
        task.worker_id = None
        task.started_at = None
        task.next_retry_at = None
        
        try:
            max_retries = int(task.payload.get("_meta", {}).get("max_retries", 3))
        except (ValueError, TypeError):
            max_retries = 3

        if task.retries <= max_retries:
            task.status = "PENDING"
            requeue_tasks.append(task)
        else:
            task.status = "FAILED"
            fail_ids.append(task.id)

        db.add(task)

    db.commit()

    for task in requeue_tasks:
        priority = task.payload.get("_meta", {}).get("priority", "normal")
        enqueue(task.id, priority=priority)
        activity_service.log_event(db=db, event_type="queued", task_id=task.id)

    for task_id in fail_ids:
        dead_letter(task_id)
        activity_service.log_event(db=db, event_type="dead-letter", task_id=task_id)


def enqueue_ready_dependents(db: Session, completed_task_id: int) -> None:
    dependent_task_ids = db.execute(
        select(TaskDependency.task_id).where(TaskDependency.depends_on_task_id == completed_task_id)
    ).scalars().all()

    for dependent_task_id in dependent_task_ids:
        dependent_task = db.execute(
            select(Task).where(Task.id == dependent_task_id)
        ).scalar_one_or_none()
        if dependent_task is None:
            continue
        if dependent_task.status not in PENDING_STATUSES:
            continue
        if dependencies_completed(db, dependent_task_id):
            priority = dependent_task.payload.get("_meta", {}).get("priority", "normal")
            enqueue(dependent_task_id, priority=priority)
            activity_service.log_event(db=db, event_type="queued", task_id=dependent_task_id)


def process_next_task(worker_id: int) -> bool:
    task_id = dequeue()
    if task_id is None:
        return False

    logger.info("Processing task", extra={"task_id": task_id, "worker_id": worker_id})

    with SessionLocal() as db:
        task = db.execute(
            select(Task).where(Task.id == task_id).with_for_update(skip_locked=True)
        ).scalar_one_or_none()
        if task is None:
            return False

        if task.status not in PENDING_STATUSES:
            return False

        if not dependencies_completed(db, task.id):
            priority = task.payload.get("_meta", {}).get("priority", "normal")
            enqueue(task.id, priority=priority)
            return False

        task.status = "RUNNING"
        task.worker_id = worker_id
        task.started_at = datetime.now(timezone.utc)
        db.add(task)
        db.commit()
        db.refresh(task)
        activity_service.log_event(db=db, event_type="picked", task_id=task.id, worker_id=worker_id)

        try:
            execute_task_work(db, task)
            error_msg = None
        except Exception as e:
            error_msg = str(e)

        # Atomically verify ownership before saving final state
        with db.no_autoflush:
            current_owner = db.execute(
                select(Task.worker_id, Task.status).where(Task.id == task.id).with_for_update()
            ).first()

        if not current_owner or current_owner.worker_id != worker_id or current_owner.status != "RUNNING":
            logger.warning("Worker lost ownership of task due to timeout, discarding results", extra={"task_id": task.id})
            db.rollback()
            return True

        if error_msg is not None:
            task.error = error_msg
            task.retries += 1
            activity_service.log_event(db=db, event_type="failed", task_id=task.id, worker_id=worker_id, details={"error": task.error})

            try:
                max_retries = int(task.payload.get("_meta", {}).get("max_retries", 3))
                retry_delay = int(task.payload.get("_meta", {}).get("retry_delay", 60))
            except (ValueError, TypeError):
                max_retries = 3
                retry_delay = 60

            if task.retries <= max_retries:
                backoff_seconds = retry_delay
                task.status = RETRY_STATUS
                task.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=backoff_seconds)
                db.add(task)
                db.commit()
                activity_service.log_event(db=db, event_type="retry", task_id=task.id, worker_id=worker_id, details={"retries": task.retries, "backoff_seconds": backoff_seconds})
                logger.info(
                    "Task failed, scheduled retry",
                    extra={
                        "task_id": task.id,
                        "retries": task.retries,
                        "backoff_seconds": backoff_seconds,
                    },
                )
                return True

            task.status = "FAILED"
            task.next_retry_at = None
            db.add(task)
            db.commit()
            dead_letter(task.id)
            activity_service.log_event(db=db, event_type="dead-letter", task_id=task.id, worker_id=worker_id)
            logger.info("Task failed", extra={"task_id": task.id, "retries": task.retries})
            return True

        task.status = "SUCCESS"
        task.next_retry_at = None
        db.add(task)
        db.commit()
        activity_service.log_event(db=db, event_type="completed", task_id=task.id, worker_id=worker_id)
        logger.info("Completed task", extra={"task_id": task.id, "worker_id": worker_id})
        enqueue_ready_dependents(db=db, completed_task_id=task.id)
    return True


def worker_loop(worker_name: str, poll_interval_seconds: int = 1, heartbeat_interval_seconds: int = 10) -> None:
    with SessionLocal() as db:
        worker = register_worker(db=db, worker_name=worker_name)
        worker_id = worker.id
        logger.info("Worker registered", extra={"worker_id": worker_id, "worker_name": worker_name})

    stop_event = threading.Event()

    def heartbeat_daemon() -> None:
        while not stop_event.is_set():
            try:
                with SessionLocal() as session:
                    send_heartbeat(db=session, worker_id=worker_id)
            except Exception as e:
                logger.error(f"Failed to send heartbeat for {worker_name}: {e}")
            stop_event.wait(heartbeat_interval_seconds)

    heartbeat_thread = threading.Thread(target=heartbeat_daemon, daemon=True)
    heartbeat_thread.start()

    try:
        while True:
            with SessionLocal() as db:
                enqueue_scheduled_tasks(db=db)
                enqueue_due_retries(db=db)
                recover_stale_workers(db=db, current_worker_id=worker_id)
                recover_timed_out_running_tasks(db=db)

            processed = process_next_task(worker_id=worker_id)
            if not processed:
                time.sleep(poll_interval_seconds)
    finally:
        stop_event.set()
        heartbeat_thread.join(timeout=1.0)
        with SessionLocal() as db:
            worker = db.execute(select(Worker).where(Worker.id == worker_id)).scalar_one_or_none()
            if worker is not None:
                worker.status = "OFFLINE"
                worker.last_heartbeat = datetime.now(timezone.utc)
                db.add(worker)
                db.commit()
                activity_service.log_event(db=db, event_type="worker_offline", worker_id=worker_id)


def run_worker(poll_interval_seconds: int = 1, heartbeat_interval_seconds: int = 10) -> None:
    initialize_worker_runtime()
    concurrency = int(os.getenv("WORKER_CONCURRENCY", "4"))
    base_name = os.getenv("WORKER_NAME") or f"worker-{socket.gethostname()}-{os.getpid()}"
    
    logger.info(f"Starting {concurrency} worker threads for {base_name}")
    
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as executor:
        futures = []
        for i in range(concurrency):
            worker_name = f"{base_name}-thread-{i}"
            futures.append(
                executor.submit(worker_loop, worker_name, poll_interval_seconds, heartbeat_interval_seconds)
            )
        
        try:
            for future in concurrent.futures.as_completed(futures):
                future.result()
        except KeyboardInterrupt:
            logger.info("Shutting down workers...")


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
    )
    run_worker()
