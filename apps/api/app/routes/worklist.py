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
    EvidenceNodeRow,
    OpenLoopRow,
    WorkflowJobRow,
    WorkflowWaitRow,
)
from apps.api.app.dependencies import ActorDep, SessionDep
from apps.api.app.settings import get_settings
from packages.contracts import LoopState, StopReason
from packages.contracts.runtime import is_susceptibility_followup

router = APIRouter(tags=["worklist"])


class WaitingEntry(BaseModel):
    patient_id: str
    encounter_id: str
    loop_id: str
    intent_id: str
    goal: str
    item_key: str
    plan_text: str | None


class WorklistEntry(WaitingEntry):
    plan_event_id: str | None
    result_event_id: str
    result_evidence_id: str
    result_summary: str
    next_item_key: str | None
    ready_at: datetime


class EventProcessingStatus(BaseModel):
    event_id: str
    status: Literal["PENDING", "DONE", "FAILED"]
    attempts: int
    last_error: str | None
    diagnostic: str | None = None
    mode: Literal["scripted", "http"]
    model: str | None


class DemoStatus(BaseModel):
    enabled: bool
    mode: Literal["scripted", "http"]
    model: str | None = None


@router.get("/demo/status", response_model=DemoStatus)
def demo_status() -> DemoStatus:
    settings = get_settings()
    mode = settings.clinloop_decision_mode if settings.demo_runtime_enabled else "scripted"
    return DemoStatus(
        enabled=settings.demo_runtime_enabled,
        mode=mode,
        model=(settings.clinloop_model_name or None) if mode == "http" else None,
    )


def _require_demo() -> None:
    if not get_settings().demo_runtime_enabled:
        raise HTTPException(status_code=404, detail="Local demo runtime is not enabled")


def _worklist_query(actor: ActorDep, state: LoopState):
    _require_demo()
    if actor.role not in {"PHYSICIAN", "CLINICIAN"}:
        raise HTTPException(status_code=403, detail="Clinician role required")
    return (
        select(OpenLoopRow, WorkflowWaitRow, ClinicalIntentRow)
        .join(WorkflowWaitRow, WorkflowWaitRow.loop_id == OpenLoopRow.loop_id)
        .join(
            ClinicalIntentRow,
            (ClinicalIntentRow.intent_id == OpenLoopRow.intent_id)
            & (ClinicalIntentRow.patient_id == OpenLoopRow.patient_id)
            & (ClinicalIntentRow.encounter_id == OpenLoopRow.encounter_id),
        )
        .where(OpenLoopRow.owner == actor.actor_id, OpenLoopRow.state == state)
    )


def _waiting_entry(
    loop: OpenLoopRow, wait: WorkflowWaitRow, intent: ClinicalIntentRow
) -> WaitingEntry:
    return WaitingEntry(
        patient_id=loop.patient_id,
        encounter_id=loop.encounter_id,
        loop_id=loop.loop_id,
        intent_id=loop.intent_id,
        goal=loop.goal,
        item_key=wait.item_key,
        plan_text=intent.text,
    )


@router.get("/worklist/waiting", response_model=list[WaitingEntry])
def list_waiting(session: SessionDep, actor: ActorDep) -> list[WaitingEntry]:
    rows = session.execute(
        _worklist_query(actor, LoopState.WAITING_EVENT).order_by(
            WorkflowWaitRow.not_before, OpenLoopRow.loop_id
        )
    )
    return [_waiting_entry(loop, wait, intent) for loop, wait, intent in rows]


@router.get("/worklist", response_model=list[WorklistEntry])
def list_ready(session: SessionDep, actor: ActorDep) -> list[WorklistEntry]:
    rows = session.execute(
        _worklist_query(actor, LoopState.RESULT_AVAILABLE)
        .add_columns(EvidenceNodeRow.claim)
        .join(
            EvidenceNodeRow,
            (EvidenceNodeRow.evidence_id == WorkflowWaitRow.ready_evidence_id)
            & (EvidenceNodeRow.loop_id == OpenLoopRow.loop_id)
            & (EvidenceNodeRow.patient_id == OpenLoopRow.patient_id),
        )
        .order_by(WorkflowWaitRow.ready_at.desc(), OpenLoopRow.loop_id)
    )
    entries = []
    for loop, wait, intent, result_summary in rows:
        if not (wait.ready_event_id and wait.ready_evidence_id and wait.ready_at):
            continue
        specimen = wait.item_key.rpartition(":")[0]
        followup_key = f"{specimen}:SUSCEPTIBILITY"
        entries.append(
            WorklistEntry(
                **_waiting_entry(loop, wait, intent).model_dump(),
                plan_event_id=intent.source_event_id,
                result_event_id=wait.ready_event_id,
                result_evidence_id=wait.ready_evidence_id,
                result_summary=result_summary,
                next_item_key=(
                    followup_key
                    if is_susceptibility_followup(wait.item_key, followup_key)
                    else None
                ),
                ready_at=wait.ready_at,
            )
        )
    return entries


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
        mode=row.decision_mode,
        model=row.model_name,
    )
