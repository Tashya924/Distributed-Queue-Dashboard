from services import redis_service


class FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, list[str]] = {}

    def lpush(self, key: str, value: int) -> int:
        values = self.store.setdefault(key, [])
        values.insert(0, str(value))
        return len(values)

    def rpop(self, key: str) -> str | None:
        values = self.store.get(key, [])
        if not values:
            return None
        return values.pop()

    def llen(self, key: str) -> int:
        return len(self.store.get(key, []))


def test_enqueue_and_dequeue_fifo(monkeypatch) -> None:
    fake = FakeRedis()
    monkeypatch.setattr(redis_service, "get_redis_client", lambda: fake)

    redis_service.enqueue(101)
    redis_service.enqueue(102)

    assert redis_service.dequeue() == 101
    assert redis_service.dequeue() == 102
    assert redis_service.dequeue() is None


def test_dead_letter_enqueue(monkeypatch) -> None:
    fake = FakeRedis()
    monkeypatch.setattr(redis_service, "get_redis_client", lambda: fake)

    redis_service.dead_letter(999)

    assert fake.llen(redis_service.DEAD_LETTER_KEY) == 1
