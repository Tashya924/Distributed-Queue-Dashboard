# Distributed Queue System

A FastAPI-based distributed task queue with PostgreSQL for durable task metadata and Redis for queue transport.

## Architecture

The system is split into API, persistence, queue transport, and worker runtime layers:

- API layer ([api/routes.py](api/routes.py))
  - Accepts task creation/status requests
  - Exposes task, worker, and metrics endpoints
- Persistence layer (PostgreSQL + SQLAlchemy)
  - SQLAlchemy models in [models/task.py](models/task.py), [models/worker.py](models/worker.py), [models/task_dependency.py](models/task_dependency.py)
  - Session/engine config in [db/session.py](db/session.py)
- Queue transport layer (Redis)
  - Queue operations in [services/redis_service.py](services/redis_service.py)
- Worker runtime ([workers/worker.py](workers/worker.py))
  - Dequeues, executes, retries, handles dependencies, and performs recovery checks
- Metrics layer ([services/metrics_service.py](services/metrics_service.py))
  - Aggregates task status counts, dead-letter size, and per-worker task counts

## Data Model

### Task
Fields:
- id
- type
- payload
- task_key (nullable, unique)
- status
- retries
- worker_id
- started_at
- next_retry_at
- created_at
- updated_at

### Worker
Fields:
- id
- name
- status
- last_heartbeat

### TaskDependency
Fields:
- task_id
- depends_on_task_id

## API Endpoints

Base prefix: `/api`

### Health
- `GET /health`
- Returns PostgreSQL and Redis availability checks.

### Tasks
- `POST /tasks`
  - Creates a task (supports optional `task_key` and `dependency_ids`)
  - Rejects missing dependencies
  - Rejects duplicate `task_key` with `409`
  - Enqueues immediately only when all dependencies are already completed

Example request:

```json
{
  "type": "email",
  "payload": {"to": "user@example.com", "template": "welcome"},
  "task_key": "welcome-user-123",
  "dependency_ids": [1, 2]
}
```

- `GET /tasks`
  - Returns all tasks ordered newest first

- `GET /tasks/{task_id}`
  - Returns task details and dependency statuses

- `PATCH /tasks/{task_id}/status`
  - Updates task status manually

### Workers
- `GET /workers`
  - Returns worker status and last heartbeat

### Metrics
- `GET /metrics`
  - Returns:
    - pending
    - running
    - success
    - failed
    - dead_letter
    - workers.tasks (per-worker task counts)

## Dependency Workflow

1. Task is submitted with optional `dependency_ids`.
2. API validates all dependency task IDs exist.
3. Task and dependency edges are stored transactionally.
4. Task is enqueued only when all dependencies are in a completed state.
5. When a task finishes successfully, worker checks dependent tasks and enqueues those whose dependencies are now satisfied.

## Idempotency

- `task_key` is unique and nullable.
- Concurrent duplicate create attempts are protected by:
  - Transactional insert path
  - Unique DB constraint
  - Integrity-error mapping to `409 Conflict`

## Worker Lifecycle

Worker loop behavior in [workers/worker.py](workers/worker.py):

1. Register or update itself as `ONLINE`.
2. Heartbeat every 10 seconds.
3. Pull next task from Redis.
4. Verify dependencies are complete.
5. Mark task `RUNNING`.
6. Execute placeholder work.
7. Mark `SUCCESS` and enqueue newly unblocked dependents.

## Retries and Dead Letter Queue

On processing failure:

- Retries increase by 1.
- Exponential backoff schedule:
  - 1st retry: 5s
  - 2nd retry: 15s
  - 3rd retry: 45s
- Task enters `RETRY_PENDING` with `next_retry_at`.
- Once due, task is re-enqueued and status resets to `PENDING`.
- If retries exceed max attempts:
  - Task is marked `FAILED`
  - Task ID is moved to dead-letter queue (`queue:dead_letter`)

## Recovery Logic

### Dead Worker Recovery

Workers with heartbeat older than 30 seconds are marked `DEAD`.
Any of their `RUNNING` tasks are reset and requeued.

### Stuck Running Task Recovery

`RUNNING` tasks older than 2 minutes are recovered:
- Requeued if retries remain
- Marked `FAILED` and dead-lettered when retries are exhausted

## Setup Instructions

## 1) Clone and install dependencies

```bash
pip install -r requirements.txt
```

## 2) Configure environment

Copy `.env.example` to `.env` and adjust values:

- `DATABASE_URL=postgresql+psycopg2://postgres:postgres@localhost:5432/queue_db`
- `REDIS_URL=redis://localhost:6379/0`
- `APP_NAME=Distributed Queue API`
- `APP_HOST=0.0.0.0`
- `APP_PORT=8000`

## 3) Start PostgreSQL and Redis

You can use local installs or Docker.

Example Docker commands:

```bash
docker run --name dq-postgres -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=queue_db -p 5432:5432 -d postgres:16
docker run --name dq-redis -p 6379:6379 -d redis:7
```

## 4) Run API server

```bash
uvicorn main:app --reload
```

API will be available at:
- http://127.0.0.1:8000/api
- Swagger UI: http://127.0.0.1:8000/docs

## 5) Run tests

```bash
pytest -q
```

## Run Multiple Workers

Run each worker in a separate terminal/process.

### Windows PowerShell

Terminal 1:

```powershell
$env:WORKER_NAME = "worker-1"
python -m workers.worker
```

Terminal 2:

```powershell
$env:WORKER_NAME = "worker-2"
python -m workers.worker
```

Terminal 3:

```powershell
$env:WORKER_NAME = "worker-3"
python -m workers.worker
```

Each worker will:
- Register itself
- Emit heartbeats
- Compete for queue items via Redis
- Recover stale work when needed

## Project Structure

- [main.py](main.py): FastAPI app bootstrap and startup/shutdown initialization
- [api/routes.py](api/routes.py): HTTP endpoints
- [models/](models/): SQLAlchemy models
- [schemas/](schemas/): Pydantic schemas
- [services/](services/): task/redis/worker/metrics services
- [workers/worker.py](workers/worker.py): worker runtime
- [db/](db/): DB and Redis connection setup
- [tests/](tests/): unit tests
