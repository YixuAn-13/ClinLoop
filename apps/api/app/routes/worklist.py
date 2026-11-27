"""Read models for the local synthetic workflow."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from apps.api.app.db_models import (
    AgentRunRow,
    ClinicalIntentRow,
    OpenLoopRow,
    WorkflowJobRow,
    WorkflowWaitRow,
)
from apps.api.app.dependencies import ActorDep, SessionDep
from apps.api.app.settings import get_settings
from packages.contracts import LoopState, StopReason

router = APIRouter(tags=["worklist"])


class WorklistEntry(BaseModel):
    patient_id: str
    encounter_id: str
    loop_id: str
    intent_id: str
    plan_event_id: str | None
    result_event_id: str
    result_evidence_id: str
    goal: str
    ready_at: datetime


class EventProcessingStatus(BaseModel):
    event_id: str
    status: Literal["PENDING", "DONE", "FAILED"]
    attempts: int
    last_error: str | None
    diagnostic: str | None = None
    mode: Literal["scripted"] = "scripted"


def _require_demo() -> None:
    if not get_settings().demo_runtime_enabled:
        raise HTTPException(status_code=404, detail="Local demo runtime is not enabled")


@router.get("/worklist", response_model=list[WorklistEntry])
def list_ready(session: SessionDep, actor: ActorDep) -> list[WorklistEntry]:
    _require_demo()
    if actor.role not in {"PHYSICIAN", "CLINICIAN"}:
        raise HTTPException(status_code=403, detail="Clinician role required")

    rows = session.execute(
        select(OpenLoopRow, WorkflowWaitRow, ClinicalIntentRow.source_event_id)
        .join(WorkflowWaitRow, WorkflowWaitRow.loop_id == OpenLoopRow.loop_id)
        .join(ClinicalIntentRow, ClinicalIntentRow.intent_id == OpenLoopRow.intent_id)
        .where(OpenLoopRow.owner == actor.actor_id, OpenLoopRow.state == LoopState.RESULT_AVAILABLE)
        .order_by(WorkflowWaitRow.ready_at.desc(), OpenLoopRow.loop_id)
    )
    return [
        WorklistEntry(
            patient_id=loop.patient_id,
            encounter_id=loop.encounter_id,
            loop_id=loop.loop_id,
            intent_id=loop.intent_id,
            plan_event_id=source_event_id,
            result_event_id=wait.ready_event_id,
            result_evidence_id=wait.ready_evidence_id,
            goal=loop.goal,
            ready_at=wait.ready_at,
        )
        for loop, wait, source_event_id in rows
        if wait.ready_event_id and wait.ready_evidence_id and wait.ready_at
    ]


@router.get("/events/{event_id}/processing", response_model=EventProcessingStatus)
def get_processing(event_id: str, session: SessionDep) -> EventProcessingStatus:
    _require_demo()
    row = session.get(WorkflowJobRow, event_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Unknown queued event")
    conflict_runs = session.scalars(
        select(AgentRunRow).where(
            AgentRunRow.trigger_event_id == event_id,
            AgentRunRow.stop_reason == StopReason.CONFLICTED_EVIDENCE,
        )
    ).all()
    diagnostic = (
        "AMBIGUOUS_RESULT"
        if any(
            step.get("reason") == "AMBIGUOUS_RESULT"
            for run in conflict_runs
            for step in (run.steps or [])
        )
        else None
    )
    return EventProcessingStatus(
        event_id=row.event_id,
        status=row.status,
        attempts=row.attempts,
        last_error=row.last_error,
        diagnostic=diagnostic,
    )
