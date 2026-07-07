import time
from sqlalchemy import select
from db.session import SessionLocal
from models.task import Task
from workers import worker

with SessionLocal() as db:
    tasks = db.execute(select(Task).where(Task.status == 'SUCCESS', Task.type == 'benchmark')).scalars().all()
    wait_times = []
    for t in tasks:
        if t.started_at and t.created_at:
            wait_times.append((t.started_at - t.created_at).total_seconds() * 1000)
    
    p95 = sorted(wait_times)[int(len(wait_times)*0.95)] if wait_times else 0
    print(f"P95: {p95}")
