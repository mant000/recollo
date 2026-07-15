from __future__ import annotations

import argparse
from uuid import uuid4

from app.core.config import get_settings
from app.db import models as _models  # noqa: F401
from app.db.session import SessionLocal
from app.modules.tasks.service import run_next_task


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Recollo background tasks.")
    parser.add_argument("--once", action="store_true", help="Process one queued task and exit.")
    args = parser.parse_args()
    settings = get_settings()
    worker_id = f"worker-{uuid4()}"

    while True:
        with SessionLocal() as db:
            task = run_next_task(db, settings=settings, worker_id=worker_id)
            db.commit()
        if args.once or task is None:
            break


if __name__ == "__main__":
    main()
