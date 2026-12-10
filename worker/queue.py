"""Job queue: Redis when REDIS_URL is set, otherwise a thread pool inside the API.

The in-process mode keeps the one-container demo simple. With Redis, the API only
enqueues and separate worker processes (python -m worker.main) do the work.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Protocol

QUEUE_KEY = "incident-investigator:jobs"


class Queue(Protocol):
    def put(self, job: dict[str, Any]) -> None: ...


class RedisQueue:
    def __init__(self, url: str) -> None:
        import redis

        # health_check_interval keeps idle connections alive; socket_timeout must be
        # longer than the blocking pop below or redis-py raises a TimeoutError.
        self.redis = redis.Redis.from_url(url, socket_timeout=30, health_check_interval=25)

    def put(self, job: dict[str, Any]) -> None:
        self.redis.rpush(QUEUE_KEY, json.dumps(job))

    def get(self, timeout_s: int = 5) -> dict[str, Any] | None:
        item = self.redis.blpop([QUEUE_KEY], timeout=timeout_s)
        return json.loads(item[1]) if item else None


class InlineQueue:
    def __init__(self, handler, workers: int = 2) -> None:
        self.handler = handler
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="investigation")

    def put(self, job: dict[str, Any]) -> None:
        self.pool.submit(self.handler, job)
