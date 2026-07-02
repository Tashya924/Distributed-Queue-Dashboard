from db.redis import get_redis_client

QUEUE_KEY_HIGH = "queue:tasks:high"
QUEUE_KEY_NORMAL = "queue:tasks:normal"
QUEUE_KEY_LOW = "queue:tasks:low"
DEAD_LETTER_KEY = "queue:dead_letter"


def enqueue(task_id: int, priority: str = "normal") -> int:
    client = get_redis_client()
    key = QUEUE_KEY_NORMAL
    if priority.lower() == "high":
        key = QUEUE_KEY_HIGH
    elif priority.lower() == "low":
        key = QUEUE_KEY_LOW
    return int(client.lpush(key, task_id))


def dequeue() -> int | None:
    client = get_redis_client()
    for key in [QUEUE_KEY_HIGH, QUEUE_KEY_NORMAL, QUEUE_KEY_LOW]:
        value = client.rpop(key)
        if value is not None:
            return int(value)
    return None


def dead_letter(task_id: int) -> int:
    client = get_redis_client()
    return int(client.lpush(DEAD_LETTER_KEY, task_id))


def remove_dead_letter(task_id: int) -> int:
    client = get_redis_client()
    return int(client.lrem(DEAD_LETTER_KEY, 0, task_id))
