"""Worker entrypoint: `python -m app.jobs.worker` (needs REDIS_URL and the backend's other settings)."""

from dotenv import load_dotenv

load_dotenv()

from rq import Worker

from app import settings
from app.jobs import get_queue
from app.jobs import runner  # also imports the job code and every table once, not per job
from app.observability import configure_logging


def main() -> None:
    settings.validate()
    if settings.redis_url() is None:
        raise RuntimeError("REDIS_URL is not set; the worker has no queue to read.")
    configure_logging()
    runner.sweep_stuck_jobs()
    queue = get_queue()
    Worker([queue], connection=queue.connection).work()


if __name__ == "__main__":
    main()
