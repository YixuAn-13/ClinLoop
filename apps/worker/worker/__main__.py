"""Run a database-polling demo worker."""

from __future__ import annotations

import argparse
import math
import os
import time

from sqlalchemy import inspect, make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError

from apps.api.app.db import build_engine, database_url
from apps.api.app.settings import get_settings
from apps.worker.worker.providers import DecisionProviderError, build_decision_provider
from apps.worker.worker.runner import run_pending


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Poll the shared ClinLoop demo database for pending events."
    )
    parser.add_argument("--once", action="store_true", help="Process one batch and exit.")
    parser.add_argument("--poll-interval", type=float, default=1.0, help="Seconds between batches.")
    options = parser.parse_args(argv)

    if os.environ.get("DEMO_RUNTIME_ENABLED", "").strip().lower() != "true":
        parser.error("Set DEMO_RUNTIME_ENABLED=true to run the demo worker.")
    database_help = "Set DATABASE_URL to the same SQLite file or postgresql+psycopg database used by the demo API."
    try:
        url = make_url(database_url())
    except (ArgumentError, RuntimeError, ValueError):
        parser.error(database_help)
    if (
        not os.environ.get("DATABASE_URL", "").strip()
        or url.database in (None, "", ":memory:", "file::memory:")
        or not (
            (url.get_backend_name() == "sqlite" and url.query.get("mode") != "memory")
            or (url.get_backend_name() == "postgresql" and url.get_driver_name() == "psycopg")
        )
    ):
        parser.error(database_help)
    if not math.isfinite(options.poll_interval) or options.poll_interval <= 0:
        parser.error("--poll-interval must be a positive number of seconds.")
    try:
        provider = build_decision_provider(get_settings())
    except DecisionProviderError as exc:
        parser.error(exc.code)

    engine = build_engine(url.render_as_string(hide_password=False))
    try:
        try:
            schema = inspect(engine)
            migrated = {"workflow_jobs", "workflow_waits"} <= set(schema.get_table_names()) and {
                "decision_mode",
                "model_name",
                "model_decision",
            } <= {column["name"] for column in schema.get_columns("workflow_jobs")}
        except SQLAlchemyError:
            parser.error("Could not connect to the configured demo database.")
        if not migrated:
            parser.error("Run python -m alembic upgrade head against the demo database first.")

        from apps.worker.worker.demo_runtime import handle_event

        if options.once:
            print(f"Attempted jobs: {run_pending(engine, handle_event, model_provider=provider)}")
            return 0

        mode = f"http ({provider.name})" if provider else "scripted"
        print(f"ClinLoop demo worker running in {mode} mode. Press Ctrl+C to stop.", flush=True)
        while True:
            attempted = run_pending(engine, handle_event, model_provider=provider)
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
