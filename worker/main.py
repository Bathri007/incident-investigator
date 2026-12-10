"""Queue consumer: python -m worker.main  (needs REDIS_URL)."""

import sys
import time

from api.store import Store
from scripts.common import setting
from worker.jobs import JobRunner
from worker.queue import RedisQueue


def main() -> int:
    url = setting("REDIS_URL", "")
    if not url:
        print("REDIS_URL is not set. Without Redis the API runs jobs itself; no worker needed.")
        return 1
    queue = RedisQueue(url)
    runner = JobRunner(Store(setting("DATABASE_URL", "")))
    print("Worker waiting for jobs ...", flush=True)
    while True:
        try:
            job = queue.get()
        except Exception as err:  # noqa: BLE001 - Redis restarted or a network blip
            print(f"Queue read failed ({err}); retrying in 3 s", flush=True)
            time.sleep(3)
            continue
        if job:
            print(f"Job {job['type']} {job['id']}", flush=True)
            runner.handle(job)


if __name__ == "__main__":
    sys.exit(main())
