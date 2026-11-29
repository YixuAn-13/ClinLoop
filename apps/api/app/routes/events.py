"""Clinical event ingest and patient timeline endpoints.

Ingest is **idempotent on ``event_id``**:

* new event      -> ``202 Accepted``
* known event_id -> ``409 Conflict`` (the first ingest is never rewritten)
* invalid body   -> ``422 Unprocessable Entity``

The local demo persists the event and job in one transaction. The foundation
mode retains its original publisher port.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from apps.api.app.db_models import AgentRunRow, Encounter, OpenLoopRow, Patient, WorkflowWaitRow
from apps.api.app.db_time import as_utc
from apps.api.app.dependencies import ActorDep, EventPublisherDep, SessionDep
from apps.api.app.repositories import ClinicalEventRepository
from apps.api.app.settings import get_settings
from packages.contracts import (
    ClinicalEvent,
    EventAcceptedResponse,
    EventType,
    LoopState,
    StopReason,
    TimelineEntry,
    TimelineResponse,
    utcnow,
)
from packages.contracts.runtime import DecisionMode

__all__ = ["router", "MAX_TIMELINE_HOURS"]

router = APIRouter(tags=["events"])

#: Upper bound on the timeline look-back window (30 days).
MAX_TIMELINE_HOURS = 24 * 30


@router.post(
    "/events",
    response_model=EventAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Ingest a clinical event",
    responses={
        409: {"description": "An event with this event_id was already ingested"},
        422: {"description": "The event payload violates the contract"},
    },
)
def ingest_event(
    event: ClinicalEvent,
    session: SessionDep,
    publisher: EventPublisherDep,
    actor: ActorDep,
) -> EventAcceptedResponse:
    """Persist a clinical event and schedule it in demo mode."""
    repo = ClinicalEventRepository(session)
    settings = get_settings()
    durable = settings.demo_runtime_enabled

    if repo.exists(event.event_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"event_id {event.event_id} has already been ingested",
        )

    model_name = None
    if durable:
        _validate_demo_event(event, session, actor, decision_mode=settings.clinloop_decision_mode)
        if settings.clinloop_decision_mode == "http":
            from apps.worker.worker.providers import DecisionProviderError, build_decision_provider

            try:
                provider = build_decision_provider(settings)
            except DecisionProviderError as exc:
                raise HTTPException(status_code=503, detail=exc.code) from None
            assert provider is not None
            model_name = provider.name

    try:
        repo.add(event)
        if durable:
            from apps.worker.worker.jobs import enqueue_event

            enqueue_event(
                session,
                event.event_id,
                decision_mode=settings.clinloop_decision_mode,
                model_name=model_name,
            )
        session.commit()
    except (ValueError, IntegrityError) as exc:
        session.rollback()
        if repo.exists(event.event_id):
            raise HTTPException(
                status_code=409, detail=f"event_id {event.event_id} has already been ingested"
            ) from exc
        raise

    if not durable:
        publisher.publish(event)

    return EventAcceptedResponse(event_id=event.event_id, accepted=True, duplicate=False)


def _validate_demo_event(
    event: ClinicalEvent, session: SessionDep, actor: ActorDep, *, decision_mode: DecisionMode
) -> None:
    from apps.worker.worker.lifecycle import validate_stage_payload
    from packages.contracts.runtime import (
        FollowupIntentCandidate,
        ModelIntentRequest,
        ResultAcknowledgement,
        is_susceptibility_followup,
    )

    if session.get_bind().dialect.name not in {"sqlite", "postgresql"}:
        raise HTTPException(status_code=503, detail="The demo requires SQLite or PostgreSQL")
    patient = session.get(Patient, event.patient_id)
    encounter = session.get(Encounter, event.encounter_id)
    if (
        patient is None
        or not patient.synthetic
        or encounter is None
        or encounter.patient_id != event.patient_id
    ):
        raise HTTPException(status_code=422, detail="Unknown synthetic patient or encounter")
    if max(event.event_time, event.source_time) > utcnow():
        raise HTTPException(status_code=422, detail="The demo event is not yet visible")
    try:
        validate_stage_payload(event, actor)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None

    payload = event.payload
    model_intent = event.event_type is EventType.NOTE_CREATED and decision_mode == "http"
    intent = model_intent or (event.event_type is EventType.NOTE_CREATED and "item_key" in payload)
    response = (
        event.event_type is EventType.PROGRESS_NOTE_CREATED and "acknowledges_event_id" in payload
    )
    if intent or response:
        if (
            actor.role not in {"PHYSICIAN", "CLINICIAN"}
            or actor.actor_id != event.actor.actor_id
            or actor.role != event.actor.role
        ):
            raise HTTPException(status_code=403, detail="Matching demo clinician identity required")
        if model_intent:
            ModelIntentRequest.bind(payload, encounter.payload.get("followup_options"))
        elif intent:
            candidate = FollowupIntentCandidate.model_validate(
                {"item_key": payload["item_key"], "goal": payload.get("goal", payload.get("text"))}
            )
            if candidate.item_key != payload["item_key"]:
                raise HTTPException(status_code=422, detail="Invalid plan item_key")
            if "text" in payload and (
                not isinstance(payload["text"], str) or not payload["text"].strip()
            ):
                raise HTTPException(status_code=422, detail="Invalid note text")
        else:
            acknowledgement = ResultAcknowledgement.model_validate(
                {k: payload[k] for k in ResultAcknowledgement.model_fields if k in payload}
            )
            identifiers = ("acknowledges_event_id", "loop_id", "next_item_key")
            if any(payload[k] != getattr(acknowledgement, k) for k in identifiers if k in payload):
                raise HTTPException(status_code=422, detail="Invalid acknowledgement identifier")
            if acknowledgement.next_item_key and not acknowledgement.loop_id:
                raise HTTPException(status_code=422, detail="A follow-up requires loop_id")
            if acknowledgement.loop_id:
                loop = session.get(OpenLoopRow, acknowledgement.loop_id)
                wait = session.get(WorkflowWaitRow, acknowledgement.loop_id)
                if (
                    loop is None
                    or wait is None
                    or (loop.patient_id, loop.encounter_id, loop.owner)
                    != (event.patient_id, event.encounter_id, actor.actor_id)
                ):
                    raise HTTPException(status_code=422, detail="Unknown matching demo loop")
                if loop.state not in {LoopState.WAITING_EVENT, LoopState.RESULT_AVAILABLE}:
                    raise HTTPException(
                        status_code=409, detail="This demo loop has already changed"
                    )
                if session.scalar(
                    select(AgentRunRow.run_id)
                    .where(
                        AgentRunRow.loop_id == loop.loop_id,
                        AgentRunRow.stop_reason == StopReason.CONFLICTED_EVIDENCE,
                    )
                    .limit(1)
                ):
                    raise HTTPException(
                        status_code=409, detail="This demo loop requires conflict review"
                    )
                if (
                    wait.ready_event_id is not None
                    and wait.ready_event_id != acknowledgement.acknowledges_event_id
                ):
                    raise HTTPException(status_code=422, detail="Result does not match the loop")
                target = ClinicalEventRepository(session).get(acknowledgement.acknowledges_event_id)
                if (
                    target is None
                    or target.event_type is not EventType.LAB_RESULT_CREATED
                    or target.actor.role not in {"LABORATORY", "LAB_SYSTEM"}
                    or (target.patient_id, target.encounter_id)
                    != (loop.patient_id, loop.encounter_id)
                    or target.payload.get("item_key") != wait.item_key
                    or target.event_time > event.event_time
                ):
                    raise HTTPException(status_code=422, detail="Result does not match the loop")
                if acknowledgement.next_item_key and not is_susceptibility_followup(
                    wait.item_key, acknowledgement.next_item_key
                ):
                    raise HTTPException(
                        status_code=422, detail="Follow-up must match this specimen"
                    )
    if event.event_type is EventType.LAB_RESULT_CREATED and "item_key" in payload:
        if (
            actor.role not in {"LABORATORY", "LAB_SYSTEM"}
            or event.actor.role != actor.role
            or event.actor.actor_id != actor.actor_id
        ):
            raise HTTPException(
                status_code=403, detail="Matching demo laboratory identity required"
            )
        item_key = payload["item_key"]
        if (
            not isinstance(item_key, str)
            or not item_key.strip()
            or item_key != item_key.strip()
            or len(item_key) > 128
        ):
            raise HTTPException(status_code=422, detail="Invalid result item_key")


@router.get(
    "/patients/{patient_id}/timeline",
    response_model=TimelineResponse,
    summary="Patient event timeline",
)
def patient_timeline(
    patient_id: str,
    session: SessionDep,
    hours: Annotated[int, Query(ge=1, le=MAX_TIMELINE_HOURS)] = 24,
) -> TimelineResponse:
    """Return the patient's events from the last ``hours``, oldest first.

    An unknown patient is not an error — it is an empty timeline, which
    the console renders as an empty state.
    """
    reference = utcnow()
    events = ClinicalEventRepository(session).timeline(patient_id, hours=hours, now=reference)

    entries = [
        TimelineEntry(
            event_id=event.event_id,
            event_type=event.event_type,
            event_time=as_utc(event.event_time),
            source_time=as_utc(event.source_time),
            actor=event.actor,
            payload_ref=event.payload_ref,
        )
        for event in events
    ]

    from datetime import timedelta

    return TimelineResponse(
        patient_id=patient_id,
        hours=hours,
        window_start=reference - timedelta(hours=hours),
        window_end=reference,
        count=len(entries),
        entries=entries,
    )
