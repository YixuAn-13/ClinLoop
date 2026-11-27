"""Run the SQLite demo worker."""

from __future__ import annotations

import argparse
import math
import os
import time

from sqlalchemy import inspect, make_url
from sqlalchemy.exc import ArgumentError

from apps.api.app.db import build_engine, database_url
from apps.worker.worker.runner import run_pending


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the ClinLoop SQLite demo worker (one process)."
    )
    parser.add_argument("--once", action="store_true", help="Process one batch and exit.")
    parser.add_argument("--poll-interval", type=float, default=1.0, help="Seconds between batches.")
    options = parser.parse_args(argv)

    if os.environ.get("DEMO_RUNTIME_ENABLED", "").strip().lower() != "true":
        parser.error("Set DEMO_RUNTIME_ENABLED=true to run the demo worker.")
    database_help = "Set DATABASE_URL to the same SQLite file used by the demo API."
    try:
        url = make_url(database_url())
    except (ArgumentError, RuntimeError, ValueError):
        parser.error(database_help)
    if (
        url.get_backend_name() != "sqlite"
        or url.database in (None, "", ":memory:", "file::memory:")
        or url.query.get("mode") == "memory"
    ):
        parser.error(database_help)
    if not math.isfinite(options.poll_interval) or options.poll_interval <= 0:
        parser.error("--poll-interval must be a positive number of seconds.")

    engine = build_engine(url.render_as_string(hide_password=False))
    try:
        if not {"workflow_jobs", "workflow_waits"} <= set(inspect(engine).get_table_names()):
            parser.error("Run python -m alembic upgrade head against this SQLite file first.")

        from apps.worker.worker.demo_runtime import handle_event

        if options.once:
            print(f"Attempted jobs: {run_pending(engine, handle_event)}")
            return 0

        print("ClinLoop demo worker running. Press Ctrl+C to stop.", flush=True)
        while True:
            attempted = run_pending(engine, handle_event)
            if attempted:
                print(f"Attempted jobs: {attempted}", flush=True)
            time.sleep(options.poll_interval)
    except KeyboardInterrupt:
        print("ClinLoop demo worker stopped.")
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
