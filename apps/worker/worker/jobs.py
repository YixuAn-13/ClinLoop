"""Durable database queue for the opt-in demo workflow."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from time import monotonic
from typing import Literal
from uuid import uuid4

from sqlalchemy import Engine, select, text
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from apps.api.app.db_models import ClinicalEventRow, Encounter, Patient, WorkflowJobRow
from apps.api.app.repositories import ClinicalEventRepository
from apps.worker.worker.providers import DecisionProviderError, IntentDecisionProvider
from packages.contracts import ClinicalEvent, EventType, utcnow
from packages.contracts.runtime import DecisionMode, ModelIntentRequest, ToolExecutionError

_MAX_ATTEMPTS = 3
_INSERT = {"sqlite": sqlite_insert, "postgresql": postgres_insert}


def enqueue_event(
    session: Session,
    event_id: str,
    *,
    decision_mode: DecisionMode = "scripted",
    model_name: str | None = None,
) -> None:
    """Stage one job in the caller's event ingest transaction."""
    insert = _INSERT.get(session.get_bind().dialect.name)
    if insert is None:
        raise ValueError("The demo workflow queue requires SQLite or PostgreSQL")
    session.flush()
    session.execute(
        insert(WorkflowJobRow)
        .values(event_id=event_id, decision_mode=decision_mode, model_name=model_name)
        .on_conflict_do_nothing(index_elements=[WorkflowJobRow.event_id])
    )


def run_pending(
    engine: Engine,
    handler: Callable[[Session, ClinicalEvent], None],
    *,
    limit: int = 10,
    model_provider: IntentDecisionProvider | None = None,
) -> int:
    """Attempt one batch of jobs. The handler leaves transaction control to the queue."""
    if engine.dialect.name not in _INSERT:
        raise ValueError("The demo workflow queue requires SQLite or PostgreSQL")
    if limit <= 0:
        return 0

    # Snapshot the batch so a failed job waits until the next poll to retry.
    pending = (
        select(WorkflowJobRow.event_id, WorkflowJobRow.decision_mode, ClinicalEventRow.event_type)
        .join(ClinicalEventRow, ClinicalEventRow.event_id == WorkflowJobRow.event_id, isouter=True)
        .where(WorkflowJobRow.status == "PENDING")
        .order_by(WorkflowJobRow.created_at, WorkflowJobRow.event_id)
        .limit(limit)
    )
    with Session(engine) as session:
        jobs = session.execute(pending).all()

    attempted = 0
    for event_id, mode, event_type in jobs:
        if mode == "http" and event_type == EventType.NOTE_CREATED:
            outcome = _prepare_model_job(engine, event_id, model_provider)
            if outcome != "APPLY":
                attempted += int(outcome == "FAILED")
                continue
        with Session(engine) as session, session.begin():
            job = _lock_pending_job(session, event_id)
            if job is None:
                continue

            try:
                with session.begin_nested():
                    event = ClinicalEventRepository(session).get(event_id)
                    if event is None:
                        raise LookupError("Queued clinical event is unavailable")
                    if engine.dialect.name == "postgresql":
                        encounter_id = session.scalar(
                            select(Encounter.encounter_id)
                            .where(
                                Encounter.encounter_id == event.encounter_id,
                                Encounter.patient_id == event.patient_id,
                            )
                            .with_for_update()
                        )
                        if encounter_id is None:
                            raise LookupError("Queued encounter is unavailable")
                    handler(session, event)
            except Exception as exc:
                # The savepoint discarded handler writes. Store only a fixed, payload-free error.
                job.last_error = (
                    exc.code
                    if isinstance(exc, (ToolExecutionError, DecisionProviderError))
                    else "EVENT_PROCESSING_FAILED"
                )
                terminal = isinstance(exc, DecisionProviderError) or job.last_error in {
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


def _lock_pending_job(
    session: Session, event_id: str, *, wait_for_lock: bool = False
) -> WorkflowJobRow | None:
    query = select(WorkflowJobRow).where(
        WorkflowJobRow.event_id == event_id, WorkflowJobRow.status == "PENDING"
    )
    if session.get_bind().dialect.name == "sqlite":
        session.execute(text("BEGIN IMMEDIATE"))
    else:
        query = query.with_for_update(skip_locked=not wait_for_lock)
    return session.scalar(query)


def _prepare_model_job(
    engine: Engine, event_id: str, provider: IntentDecisionProvider | None
) -> Literal["APPLY", "FAILED", "SKIP"]:
    """Claim one HTTP request, close the transaction, then checkpoint the response."""
    with Session(engine) as session, session.begin():
        job = _lock_pending_job(session, event_id)
        if job is None:
            return "SKIP"
        previous = job.model_decision
        if previous is not None:
            if previous["state"] == "READY":
                return "APPLY"
            if previous["expires_at"] > utcnow().timestamp():
                return "SKIP"
            # A crashed/expired caller may already have incurred cost. Do not resend blindly.
            _fail_model_job(job, "MODEL_INTERRUPTED")
            return "FAILED"
        if provider is None or provider.name != job.model_name:
            _fail_model_job(job, "MODEL_CONFIG_MISMATCH")
            return "FAILED"
        event = ClinicalEventRepository(session).get(event_id)
        try:
            if event is None:
                raise DecisionProviderError("MODEL_CONTEXT_INVALID")
            request = model_request_for_event(session, event)
        except DecisionProviderError as exc:
            _fail_model_job(job, exc.code)
            return "FAILED"
        claim = {
            "state": "IN_FLIGHT",
            "call_id": uuid4().hex,
            "expires_at": utcnow().timestamp() + provider.timeout_seconds + 5,
        }
        job.model_decision = claim

    started = monotonic()
    try:
        decision = asyncio.run(provider.decide(request))
        error = None
    except DecisionProviderError as exc:
        error = exc.code
    except Exception:
        error = "MODEL_TRANSPORT_ERROR"

    with Session(engine) as session, session.begin():
        # A competing poll may briefly inspect the claim; wait to save the only response.
        job = _lock_pending_job(session, event_id, wait_for_lock=True)
        if job is None or job.model_decision != claim:
            return "SKIP"
        if error is not None:
            _fail_model_job(job, error, duration_ms=round((monotonic() - started) * 1000))
            return "FAILED"
        job.model_decision = {
            "state": "READY",
            "call_id": claim["call_id"],
            **decision.model_dump(mode="json"),
        }
    return "APPLY"


def model_request_for_event(session: Session, event: ClinicalEvent) -> ModelIntentRequest:
    patient = session.get(Patient, event.patient_id)
    encounter = session.get(Encounter, event.encounter_id)
    if (
        patient is None
        or not patient.synthetic
        or encounter is None
        or encounter.patient_id != event.patient_id
        or event.event_type is not EventType.NOTE_CREATED
        or event.actor.role not in {"PHYSICIAN", "CLINICIAN"}
    ):
        raise DecisionProviderError("MODEL_CONTEXT_INVALID")
    try:
        return ModelIntentRequest.bind(event.payload, encounter.payload.get("followup_options"))
    except ValueError:
        raise DecisionProviderError("MODEL_CONTEXT_INVALID") from None


def _fail_model_job(job: WorkflowJobRow, code: str, *, duration_ms: int | None = None) -> None:
    decision = job.model_decision or {}
    job.model_decision = {
        "state": "FAILED",
        "call_id": decision.get("call_id"),
        "duration_ms": duration_ms,
        "error_code": code,
    }
    job.last_error = code
    job.status = "FAILED"
    job.attempts += 1
