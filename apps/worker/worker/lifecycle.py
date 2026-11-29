"""Persist scoped order evidence and check explicit handoff snapshots."""

from __future__ import annotations

from datetime import datetime
from hashlib import sha256

from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.app.db_models import (
    AgentRunRow,
    ClinicalEventRow,
    ClinicalIntentRow,
    OpenLoopRow,
    WorkflowWaitRow,
)
from apps.api.app.repositories import (
    AgentRunRepository,
    AuditRepository,
    EvidenceRepository,
    FindingRepository,
    event_row_to_contract,
)
from packages.contracts import (
    ActorRef,
    AgentRun,
    ClinicalEvent,
    EventType,
    EvidenceNode,
    Finding,
    FindingType,
    LoopState,
    StopReason,
    ToolCall,
    TrustLevel,
)

_CLINICIANS = {"PHYSICIAN", "CLINICIAN"}
_ORDER_ACTORS = _CLINICIANS | {"ORDER_SYSTEM", "NURSE"}
_LAB_ACTORS = {"LABORATORY", "LAB_SYSTEM"}
_SOURCES = {
    EventType.NOTE_CREATED: "NOTES",
    EventType.ORDER_UPDATED: "ORDERS",
    EventType.LAB_RESULT_CREATED: "LABS",
    EventType.PROGRESS_NOTE_CREATED: "PROGRESS_NOTES",
}
_STAGES = {
    EventType.NOTE_CREATED: "PLAN",
    EventType.LAB_RESULT_CREATED: "RESULT",
    EventType.PROGRESS_NOTE_CREATED: "RESPONSE",
}


def validate_stage_payload(event: ClinicalEvent, actor: ActorRef) -> None:
    if event.event_type is EventType.ORDER_UPDATED and "stage" in event.payload:
        if actor.role not in _ORDER_ACTORS or (actor.actor_id, actor.role) != (
            event.actor.actor_id,
            event.actor.role,
        ):
            raise PermissionError("Matching order or clinician identity required")
        key = event.payload.get("item_key")
        if (
            event.payload.get("stage") not in ("ORDER", "EXECUTION")
            or not isinstance(key, str)
            or not key
            or key != key.strip()
            or len(key) > 128
        ):
            raise ValueError("Order record requires a matching item_key and stage")
    if event.event_type is EventType.HANDOFF_STARTED and "item_keys" in event.payload:
        if actor.role not in _CLINICIANS or (actor.actor_id, actor.role) != (
            event.actor.actor_id,
            event.actor.role,
        ):
            raise PermissionError("Matching clinician identity required")
        keys = event.payload["item_keys"]
        if (
            not isinstance(keys, list)
            or len(keys) > 200
            or not all(
                isinstance(key, str) and 0 < len(key) <= 128 and key == key.strip() for key in keys
            )
        ):
            raise ValueError("Handoff snapshot requires an item_keys array")


def _key(prefix: str, *parts: str) -> str:
    return f"{prefix}-{sha256(chr(0).join(parts).encode()).hexdigest()[:32]}"


def _tracked_waits(session: Session, event: ClinicalEvent):
    return session.execute(
        select(OpenLoopRow, WorkflowWaitRow)
        .join(WorkflowWaitRow, WorkflowWaitRow.loop_id == OpenLoopRow.loop_id)
        .where(
            OpenLoopRow.patient_id == event.patient_id,
            OpenLoopRow.encounter_id == event.encounter_id,
            OpenLoopRow.state.notin_((LoopState.RESOLVED, LoopState.CANCELLED)),
        )
        .order_by(OpenLoopRow.loop_id)
    )


def _visible_records(
    session: Session,
    event: ClinicalEvent,
    source_types: tuple[EventType, ...],
    *,
    clinical_cutoff: datetime,
    receipt_cutoff: datetime,
) -> list[ClinicalEvent]:
    statement = (
        select(ClinicalEventRow)
        .where(
            ClinicalEventRow.patient_id == event.patient_id,
            ClinicalEventRow.encounter_id == event.encounter_id,
            ClinicalEventRow.event_type.in_(source_types),
            ClinicalEventRow.event_time <= clinical_cutoff,
            ClinicalEventRow.source_time <= clinical_cutoff,
            ClinicalEventRow.created_at <= receipt_cutoff,
        )
        .order_by(ClinicalEventRow.event_time, ClinicalEventRow.event_id)
    )
    return [event_row_to_contract(row) for row in session.scalars(statement)]


def _order_record(record: ClinicalEvent, item_key: str) -> bool:
    return (
        record.event_type is EventType.ORDER_UPDATED
        and record.actor.role in _ORDER_ACTORS
        and record.payload.get("item_key") == item_key
        and record.payload.get("stage") in ("ORDER", "EXECUTION")
    )


def _attach(session: Session, loop: OpenLoopRow, item_key: str, record: ClinicalEvent) -> str:
    ref = _key("EVD", loop.loop_id, record.event_id)
    text = record.payload.get("text")
    stage = (
        record.payload["stage"]
        if record.event_type is EventType.ORDER_UPDATED
        else _STAGES[record.event_type]
    )
    EvidenceRepository(session).append(
        EvidenceNode(
            evidence_id=ref,
            patient_id=loop.patient_id,
            encounter_id=loop.encounter_id,
            source_type=_SOURCES[record.event_type],
            source_id=record.payload_ref,
            observed_at=record.event_time,
            claim=text
            if isinstance(text, str) and text.strip()
            else f"来源记录 {record.payload_ref}",
            provenance={"event_id": record.event_id, "item_key": item_key, "stage": stage},
            trust_level=TrustLevel.CLINICIAN_CONFIRMED
            if record.event_type is EventType.PROGRESS_NOTE_CREATED
            else TrustLevel.SYSTEM_VERIFIED,
        ),
        loop_id=loop.loop_id,
    )
    return ref


def record_stages(session: Session, event: ClinicalEvent, as_of: datetime) -> None:
    """Keep order/execution facts with the same specimen's registered wait."""
    if event.event_type not in {EventType.NOTE_CREATED, EventType.ORDER_UPDATED}:
        return
    records = _visible_records(
        session, event, (EventType.ORDER_UPDATED,), clinical_cutoff=as_of, receipt_cutoff=as_of
    )
    if not records:
        return
    for loop, wait in _tracked_waits(session, event):
        for record in records:
            if _order_record(record, wait.item_key):
                _attach(session, loop, wait.item_key, record)


def _deadline(record: ClinicalEvent) -> datetime | None:
    value = record.payload.get("expected_by", record.payload.get("deadline"))
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def _gaps(loop, wait, plan, records, item_keys, cutoff):
    orders = [record for record in records if _order_record(record, wait.item_key)]
    order = next((record for record in orders if record.payload["stage"] == "ORDER"), None)
    executed = any(record.payload["stage"] == "EXECUTION" for record in orders)
    result = next(
        (
            record
            for record in records
            if record.event_type is EventType.LAB_RESULT_CREATED
            and record.actor.role in _LAB_ACTORS
            and record.payload.get("item_key") == wait.item_key
            and record.event_id == wait.ready_event_id
        ),
        None,
    )
    response = next(
        (
            record
            for record in records
            if result
            and record.event_type is EventType.PROGRESS_NOTE_CREATED
            and record.actor.role in _CLINICIANS
            and record.actor.actor_id == loop.owner
            and record.event_time >= result.event_time
            and record.payload.get("acknowledges_event_id") == result.event_id
            and record.payload.get("loop_id") in (None, loop.loop_id)
        ),
        None,
    )
    deadline = _deadline(plan)
    # A delay during a documented wait is normal. Missing downstream records
    # are evaluated only at a checkpoint after a recorded deadline.
    if deadline is not None and cutoff >= deadline:
        if order is None:
            yield (
                FindingType.PLAN_WITHOUT_ORDER,
                plan,
                ["ORDERS"],
                "已过计划时限，查询范围内未见匹配医嘱。",
            )
        if order is not None and not executed:
            yield (
                FindingType.ORDER_WITHOUT_EXECUTION,
                order,
                ["ORDERS"],
                "已过计划时限，查询范围内未见匹配执行记录。",
            )
        if result is not None and response is None:
            yield (
                FindingType.RESULT_WITHOUT_ACKNOWLEDGEMENT,
                result,
                ["LABS", "PROGRESS_NOTES"],
                "已过计划时限，查询范围内未见对应医生响应。",
            )
    if plan.payload.get("handoff_required") is True and wait.item_key not in item_keys:
        yield (
            FindingType.LOOP_MISSING_FROM_HANDOFF,
            response or plan,
            ["NOTES", "HANDOFF"],
            "本次交接记录未列出仍需交接的事项。",
        )


def inspect_handoff(session: Session, event: ClinicalEvent, as_of: datetime) -> None:
    """Report missing records at an explicit, scoped checkpoint for clinician review."""
    if event.event_type is not EventType.HANDOFF_STARTED or event.actor.role not in _CLINICIANS:
        return
    item_keys = event.payload.get("item_keys")
    if not isinstance(item_keys, list) or not all(
        isinstance(key, str) and key for key in item_keys
    ):
        return
    cutoff = min(max(event.event_time, event.source_time), as_of)
    records = _visible_records(
        session,
        event,
        tuple(_SOURCES),
        clinical_cutoff=cutoff,
        receipt_cutoff=min(event.ingested_at, as_of),
    )
    visible_by_id = {record.event_id: record for record in records}
    loops = _tracked_waits(session, event).all()
    has_child = {parent for loop, _wait in loops for parent in loop.depends_on}
    findings = FindingRepository(session)
    for loop, wait in loops:
        if loop.state == LoopState.ACKNOWLEDGED and loop.loop_id in has_child:
            continue
        source_id = session.scalar(
            select(ClinicalIntentRow.source_event_id).where(
                ClinicalIntentRow.intent_id == loop.intent_id,
                ClinicalIntentRow.patient_id == loop.patient_id,
                ClinicalIntentRow.encounter_id == loop.encounter_id,
            )
        )
        plan = visible_by_id.get(source_id)
        if (
            plan is None
            or plan.event_type is not EventType.NOTE_CREATED
            or plan.actor.role not in _CLINICIANS
        ):
            continue
        # A dependent wait shares the original plan, but order/execution gaps
        # only apply to the original ordered test, not a subsequent drug report.
        checks = list(_gaps(loop, wait, plan, records, item_keys, cutoff))
        if loop.depends_on:
            checks = [
                check
                for check in checks
                if check[0]
                in {
                    FindingType.RESULT_WITHOUT_ACKNOWLEDGEMENT,
                    FindingType.LOOP_MISSING_FROM_HANDOFF,
                }
            ]
        run_id = _key("RUN", loop.loop_id, event.event_id)
        preceding_run = session.scalar(
            select(AgentRunRow.run_id)
            .where(AgentRunRow.loop_id == loop.loop_id)
            .order_by(AgentRunRow.started_at.desc(), AgentRunRow.run_id.desc())
            .limit(1)
        )
        findings_ids = []
        for kind, record, sources, claim in checks:
            finding_id = _key("FND", loop.loop_id, kind.value)
            if findings.get(finding_id) is None:
                evidence_id = _attach(session, loop, wait.item_key, record)
                findings.add(
                    Finding(
                        finding_id=finding_id,
                        patient_id=loop.patient_id,
                        loop_id=loop.loop_id,
                        intent_id=loop.intent_id,
                        finding_type=kind,
                        claim=claim,
                        supporting_evidence=[evidence_id],
                        searched_sources=sources,
                        confidence=1,
                        requires_review=True,
                        source_run_id=run_id,
                        detected_at=cutoff,
                    )
                )
            findings_ids.append(finding_id)
        calls = [
            ToolCall(
                tool_name="get_workflow_checkpoint",
                arguments={
                    "patient_id": loop.patient_id,
                    "encounter_id": loop.encounter_id,
                    "item_key": wait.item_key,
                    "as_of": cutoff.isoformat(),
                    "searched_sources": [*_SOURCES.values(), "HANDOFF"],
                },
                result_ref=event.event_id,
            )
        ]
        AgentRunRepository(session).create(
            AgentRun(
                run_id=run_id,
                loop_id=loop.loop_id,
                intent_id=loop.intent_id,
                trigger_event_id=event.event_id,
                resumed_from_run_id=preceding_run,
                plan=["核对医嘱、执行、结果、医生响应与本次交接"],
                tool_calls=calls,
                finding_ids=findings_ids,
                stop_reason=StopReason.REQUIRES_CLINICIAN_REVIEW
                if findings_ids
                else StopReason.SUFFICIENT_EVIDENCE,
                started_at=as_of,
                finished_at=as_of,
            )
        )
        AuditRepository(session).append(
            entity_type="open_loop",
            entity_id=loop.loop_id,
            action="handoff_checkpoint",
            actor=event.actor,
            source_run_id=run_id,
            payload={"event_id": event.event_id},
        )
