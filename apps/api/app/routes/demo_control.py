"""Advance or restart the seven-step synthetic classroom scenario."""

from __future__ import annotations

from itertools import chain
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, text

from apps.api.app.db import Base
from apps.api.app.db_models import (
    ClinicalEventRow,
    HandoffReportRow,
    Patient,
    WorkflowJobRow,
    WorkflowWaitRow,
)
from apps.api.app.db_time import as_utc
from apps.api.app.dependencies import EventPublisherDep, SessionDep
from apps.api.app.routes.events import ingest_event
from apps.api.app.routes.handoff import draft
from apps.api.app.routes.worklist import _require_demo, list_ready
from apps.api.app.settings import get_settings
from packages.contracts import ActorRef, ClinicalEvent, EventType, utcnow
from packages.fixtures.live import demo_events, demo_order_events, seed_live_cases

router = APIRouter(prefix="/demo/scenario", tags=["demo"], dependencies=[Depends(_require_demo)])

TITLES = (
    "两位患者查房计划与医嘱入库",
    "患者 B 尿培养结果先到",
    "患者 A 其他标本结果到达（隔离不唤醒）",
    "患者 A 血培养阳性结果到达（含重复 409 验证）",
    "医生确认 A 结果并建立同标本药敏等待",
    "患者 A 药敏结果到达（二次恢复取证）",
    "生成患者 A 交接草稿（待人工核对封存）",
)
DOCTOR = ActorRef(actor_id="DR-001", role="PHYSICIAN")


class ScenarioStep(BaseModel):
    index: int
    title: str
    status: Literal["PENDING", "DONE"]


class ScenarioState(BaseModel):
    total_steps: int = len(TITLES)
    current_step: int
    steps: list[ScenarioStep]


class StepRequest(BaseModel):
    step: int | None = Field(default=None, ge=1, le=len(TITLES), strict=True)


class StepResponse(BaseModel):
    step: int
    event_ids: list[str]
    summary: str
    state: ScenarioState
    duplicate_check_status: Literal[409] | None = None
    handoff_id: str | None = None


def _require_sqlite(session: SessionDep) -> str:
    bind = session.get_bind()
    if bind.dialect.name != "sqlite":
        raise HTTPException(status_code=403, detail="Scenario controls require a demo SQLite file")
    return bind.url.database or ""


def _scenario_events(session: SessionDep) -> list[list[ClinicalEvent]]:
    anchor = utcnow()
    model_mode = get_settings().clinloop_decision_mode == "http"
    events = demo_events(anchor, model=model_mode)
    existing = session.get(ClinicalEventRow, events[0].event_id)
    if existing is not None:
        # Keep the original simulation clock across requests or a restart.
        anchor += as_utc(existing.source_time) - events[0].source_time
        events = demo_events(anchor, model=model_mode)
    a, b, b_result, wrong, a_result, response, susceptibility = events
    return [
        [a, *demo_order_events(a), b, *demo_order_events(b)],
        [b_result],
        [wrong],
        [a_result],
        [response],
        [susceptibility],
        [],
    ]


def _confirmation_id(session: SessionDep, response: ClinicalEvent) -> str:
    rows = session.scalars(
        select(ClinicalEventRow)
        .where(
            ClinicalEventRow.patient_id == response.patient_id,
            ClinicalEventRow.encounter_id == response.encounter_id,
            ClinicalEventRow.event_type == EventType.PROGRESS_NOTE_CREATED,
            ClinicalEventRow.actor_id == response.actor.actor_id,
            ClinicalEventRow.actor_role == response.actor.role,
        )
        .order_by(ClinicalEventRow.created_at, ClinicalEventRow.event_id)
    )
    for row in rows:
        if all(
            row.payload.get(key) == response.payload[key]
            for key in ("acknowledges_event_id", "next_item_key")
        ):
            return row.event_id
    return response.event_id


def _handoff_id(session: SessionDep, result: ClinicalEvent) -> str | None:
    loop_id = session.scalar(
        select(WorkflowWaitRow.loop_id).where(WorkflowWaitRow.ready_event_id == result.event_id)
    )
    if loop_id is None:
        return None
    drafts = session.scalars(
        select(HandoffReportRow).where(
            HandoffReportRow.patient_id == result.patient_id,
            HandoffReportRow.encounter_id == result.encounter_id,
        )
    )
    return next((report.handoff_id for report in drafts if loop_id in report.loop_ids), None)


def _progress(session: SessionDep, groups: list[list[ClinicalEvent]]):
    ids = [[event.event_id for event in group] for group in groups]
    ids[4] = [_confirmation_id(session, groups[4][0])]
    jobs = {
        row.event_id: row
        for row in session.scalars(
            select(WorkflowJobRow).where(
                WorkflowJobRow.event_id.in_(list(chain.from_iterable(ids)))
            )
        )
    }
    report = _handoff_id(session, groups[5][0])
    completed = [
        all(event_id in jobs and jobs[event_id].status == "DONE" for event_id in group)
        for group in ids[:-1]
    ] + [report is not None]
    count = next((index for index, done in enumerate(completed) if not done), len(TITLES))
    state = ScenarioState(
        current_step=count,
        steps=[
            ScenarioStep(index=index, title=title, status="DONE" if done else "PENDING")
            for index, (title, done) in enumerate(zip(TITLES, completed, strict=True), start=1)
        ],
    )
    return state, ids, jobs, report


@router.get("/state", response_model=ScenarioState)
def scenario_state(session: SessionDep) -> ScenarioState:
    _require_sqlite(session)
    return _progress(session, _scenario_events(session))[0]


@router.post("/step", response_model=StepResponse)
def scenario_step(
    session: SessionDep, publisher: EventPublisherDep, body: StepRequest | None = None
) -> StepResponse:
    _require_sqlite(session)
    groups = _scenario_events(session)
    state, ids, jobs, handoff_id = _progress(session, groups)
    next_step = state.current_step + 1
    step = (body.step if body else None) or min(next_step, len(TITLES))
    if step > next_step:
        raise HTTPException(status_code=409, detail=f"Wait for step {next_step} before continuing")
    duplicates = None
    step_ids = ids[step - 1]
    if step == len(TITLES):
        if handoff_id is None:
            # Two requests can reach the last step before either has written the draft.
            session.rollback()
            session.execute(text("BEGIN IMMEDIATE"))
            result = groups[5][0]
            handoff_id = _handoff_id(session, result)
            if handoff_id is None:
                if not any(
                    entry.result_event_id == result.event_id
                    for entry in list_ready(session, DOCTOR)
                ):
                    raise HTTPException(
                        status_code=409, detail="The follow-up needs to be available"
                    )
                handoff_id = draft(
                    result.patient_id, session, DOCTOR, result.encounter_id
                ).handoff_id
    else:
        for event, event_id in zip(groups[step - 1], step_ids, strict=True):
            job = jobs.get(event_id)
            if job is not None and job.status == "FAILED":
                raise HTTPException(status_code=409, detail=f"{event_id}: {job.last_error}")
            if job is None:
                if step == 5:
                    entry = next(
                        (
                            entry
                            for entry in list_ready(session, DOCTOR)
                            if entry.result_event_id == event.payload["acknowledges_event_id"]
                        ),
                        None,
                    )
                    if entry is None:
                        raise HTTPException(status_code=409, detail="The result is not available")
                    event.payload["loop_id"] = entry.loop_id
                elif step == 6:
                    note = session.get(ClinicalEventRow, ids[4][0])
                    if note is not None and event.event_time < max(
                        as_utc(note.event_time), as_utc(note.source_time)
                    ):
                        # A clinician can acknowledge the result at the current wall-clock time.
                        event.source_time = utcnow()
                        event.event_time = event.source_time
                _submit(event, session, publisher)
            if step == 4:
                duplicates = _submit(event, session, publisher)
    return StepResponse(
        step=step,
        event_ids=step_ids,
        summary=TITLES[step - 1],
        state=_progress(session, groups)[0],
        duplicate_check_status=duplicates,
        handoff_id=handoff_id if step == len(TITLES) else None,
    )


def _submit(event: ClinicalEvent, session: SessionDep, publisher: EventPublisherDep):
    try:
        ingest_event(event, session, publisher, event.actor)
    except HTTPException as exc:
        if exc.status_code != 409 or session.get(ClinicalEventRow, event.event_id) is None:
            raise
        if session.get(WorkflowJobRow, event.event_id) is None:
            raise HTTPException(
                status_code=409,
                detail=f"Event {event.event_id} has no demo job. Reset the scenario to continue.",
            ) from exc
        return 409
    return None


@router.post("/reset", response_model=ScenarioState)
def reset_scenario(session: SessionDep) -> ScenarioState:
    filename = Path(_require_sqlite(session)).name.lower()
    if not filename.startswith(("demo", "review")) or session.scalar(
        select(Patient.patient_id).where(Patient.synthetic.is_(False)).limit(1)
    ):
        raise HTTPException(status_code=403, detail="Reset requires a dedicated demo SQLite file")
    for table in reversed(Base.metadata.sorted_tables):
        session.execute(delete(table))
    seed_live_cases(session)
    session.commit()
    return scenario_state(session)
