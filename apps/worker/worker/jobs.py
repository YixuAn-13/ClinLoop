"""Durable SQLite queue for the opt-in demo workflow."""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import Engine, select, text
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from apps.api.app.db_models import WorkflowJobRow
from apps.api.app.repositories import ClinicalEventRepository
from packages.contracts import ClinicalEvent
from packages.contracts.runtime import ToolExecutionError

_MAX_ATTEMPTS = 3


def enqueue_event(session: Session, event_id: str) -> None:
    """Stage one job in the caller's event ingest transaction."""
    if session.get_bind().dialect.name != "sqlite":
        raise ValueError("The demo workflow queue requires SQLite")
    session.flush()
    session.execute(
        insert(WorkflowJobRow)
        .values(event_id=event_id)
        .on_conflict_do_nothing(index_elements=[WorkflowJobRow.event_id])
    )


def run_pending(
    engine: Engine,
    handler: Callable[[Session, ClinicalEvent], None],
    *,
    limit: int = 10,
) -> int:
    """Attempt one batch of jobs. The handler leaves transaction control to the queue."""
    if engine.dialect.name != "sqlite":
        raise ValueError("The demo workflow queue requires SQLite")
    if limit <= 0:
        return 0

    # Snapshot the batch so a failed job waits until the next poll to retry.
    pending = (
        select(WorkflowJobRow.event_id)
        .where(WorkflowJobRow.status == "PENDING")
        .order_by(WorkflowJobRow.created_at, WorkflowJobRow.event_id)
        .limit(limit)
    )
    with Session(engine) as session:
        event_ids = list(session.scalars(pending))

    attempted = 0
    for event_id in event_ids:
        with Session(engine) as session, session.begin():
            # Take the SQLite write lock before checking whether another worker finished this job.
            session.execute(text("BEGIN IMMEDIATE"))
            job = session.get(WorkflowJobRow, event_id)
            if job is None or job.status != "PENDING":
                continue

            try:
                with session.begin_nested():
                    event = ClinicalEventRepository(session).get(event_id)
                    if event is None:
                        raise LookupError("Queued clinical event is unavailable")
                    handler(session, event)
            except Exception as exc:
                # The savepoint discarded handler writes. Store only a fixed, payload-free error.
                job.last_error = (
                    exc.code if isinstance(exc, ToolExecutionError) else "EVENT_PROCESSING_FAILED"
                )
                terminal = isinstance(exc, ToolExecutionError) and exc.code in {
                    "AMBIGUOUS_ACKNOWLEDGEMENT",
                    "ACKNOWLEDGEMENT_STALE",
                    "ACKNOWLEDGEMENT_BLOCKED",
                    "INVALID_FOLLOWUP",
                }
                if terminal or job.attempts + 1 >= _MAX_ATTEMPTS:
                    job.status = "FAILED"
            else:
                job.status = "DONE"
                job.last_error = None
            job.attempts += 1
            attempted += 1

    return attempted
