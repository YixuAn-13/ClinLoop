"""Validate prepared note decisions and execute the durable synthetic workflow."""

from __future__ import annotations

from hashlib import sha256

from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.app.db_models import AgentRunRow, OpenLoopRow, WorkflowJobRow, WorkflowWaitRow
from apps.api.app.repositories import (
    AgentRunRepository,
    AuditRepository,
    ClinicalEventRepository,
    ClinicalIntentRepository,
    EvidenceRepository,
    LoopRepository,
)
from apps.api.app.settings import get_settings
from apps.worker.worker.investigator import DynamicInvestigator
from apps.worker.worker.jobs import model_request_for_event
from apps.worker.worker.lifecycle import inspect_handoff, record_stages
from apps.worker.worker.providers import DecisionProviderError
from apps.worker.worker.workflow_tools import workflow_tools
from packages.contracts import (
    ActorRef,
    AgentRun,
    AgentStep,
    AgentStepKind,
    ClinicalEvent,
    ClinicalIntent,
    EventType,
    EvidenceNode,
    IntentType,
    LoopState,
    OpenLoop,
    StopReason,
    ToolCall,
    TrustLevel,
    utcnow,
)
from packages.contracts.runtime import (
    FollowupIntentCandidate,
    InvestigationScope,
    ResultAcknowledgement,
    ToolExecutionError,
    ToolObservation,
    is_susceptibility_followup,
)
from packages.domain.guard import CandidateStateChange, Guard

RESULT_EVENT = EventType.LAB_RESULT_CREATED
CLINICIAN_ROLES = frozenset({"PHYSICIAN", "CLINICIAN"})


def _key(prefix: str, *parts: str) -> str:
    digest = sha256("\x00".join(parts).encode()).hexdigest()[:32]
    return f"{prefix}-{digest}"


def proposed_followup(event: ClinicalEvent) -> FollowupIntentCandidate | None:
    if "item_key" not in event.payload or event.actor.role not in CLINICIAN_ROLES:
        return None
    return FollowupIntentCandidate(
        item_key=event.payload["item_key"],
        goal=event.payload.get("goal", event.payload.get("text")),
    )


def _acknowledgement(event: ClinicalEvent) -> ResultAcknowledgement | None:
    if "acknowledges_event_id" not in event.payload or event.actor.role not in CLINICIAN_ROLES:
        return None
    return ResultAcknowledgement.model_validate(
        {
            key: event.payload[key]
            for key in ResultAcknowledgement.model_fields
            if key in event.payload
        }
    )


def _required_records(observation: ToolObservation) -> list[ClinicalEvent]:
    if not observation.ok:
        raise ToolExecutionError(observation.error_code or "TOOL_QUERY_FAILED")
    return observation.records


def _tool_call(
    observation: ToolObservation, *, target_id: str | None = None, result_id: str | None = None
) -> ToolCall:
    arguments = observation.scope.model_dump(mode="json")
    if target_id is not None:
        arguments["result_event_id"] = target_id
    return ToolCall(
        tool_name=observation.tool_name,
        arguments=arguments,
        result_ref=result_id or (observation.records[0].event_id if observation.records else None),
        ok=observation.ok,
        error_code=observation.error_code,
    )


class DemoWorkflow:
    def __init__(
        self,
        session: Session,
        job: WorkflowJobRow | None = None,
        *,
        investigation_mode: str | None = None,
    ):
        self.session = session
        self.as_of = utcnow()
        self.decision_mode = job.decision_mode if job is not None else "scripted"
        self.investigation_mode = investigation_mode or get_settings().clinloop_investigation_mode
        self.model_name = job.model_name if job is not None else None
        self.model_decision = job.model_decision if job is not None else None
        self.tools = workflow_tools(session)
        self.events = ClinicalEventRepository(session)
        self.intents = ClinicalIntentRepository(session)
        self.loops = LoopRepository(session)
        self.evidence = EvidenceRepository(session)
        self.runs = AgentRunRepository(session)

    def handle(self, event: ClinicalEvent) -> None:
        if event.event_type is EventType.NOTE_CREATED:
            self._intake(event)
        elif event.event_type is RESULT_EVENT:
            self._result_arrived(event)
        elif event.event_type is EventType.PROGRESS_NOTE_CREATED:
            self._response_arrived(event)
        record_stages(self.session, event, self.as_of)
        inspect_handoff(self.session, event, self.as_of)

    def _intake(self, event: ClinicalEvent) -> None:
        if self.decision_mode == "http":
            candidate = self._model_followup(event)
            if candidate is None:
                self._save_run(
                    AgentRun(
                        run_id=_key("RUN", event.event_id),
                        trigger_event_id=event.event_id,
                        plan=["模型未从登记检查中识别到明确的跟进事项"],
                        stop_reason=StopReason.SUFFICIENT_EVIDENCE,
                        finished_at=utcnow(),
                    ),
                    include_model_call=True,
                )
                return
        else:
            candidate = proposed_followup(event)
        if candidate is None:
            return
        intent = ClinicalIntent(
            intent_id=_key("INT", event.event_id),
            patient_id=event.patient_id,
            encounter_id=event.encounter_id,
            intent_type=IntentType.FOLLOW_RESULT,
            text=event.payload.get("text") or candidate.goal,
            expected_evidence=[candidate.item_key],
            source_event_id=event.event_id,
        )
        self.intents.add(intent)
        self._start_wait(intent, candidate, event, original_plan=event)

    def _model_followup(self, event: ClinicalEvent) -> FollowupIntentCandidate | None:
        if self.model_decision is None or self.model_decision["state"] != "READY":
            raise DecisionProviderError("MODEL_INTERRUPTED")
        item_key = self.model_decision["item_key"]
        request = model_request_for_event(self.session, event)
        if item_key is None:
            return None
        for option in request.followup_options:
            if option.item_key == item_key:
                return FollowupIntentCandidate(item_key=option.item_key, goal=option.label)
        raise DecisionProviderError("MODEL_SELECTION_INVALID")

    def _start_wait(
        self,
        intent: ClinicalIntent,
        candidate: FollowupIntentCandidate,
        event: ClinicalEvent,
        *,
        original_plan: ClinicalEvent,
        predecessor: OpenLoop | None = None,
        previous_run: str | None = None,
    ) -> None:
        loop = OpenLoop(
            loop_id=_key("LOOP", intent.intent_id, event.event_id, candidate.item_key),
            patient_id=intent.patient_id,
            encounter_id=intent.encounter_id,
            intent_id=intent.intent_id,
            goal=candidate.goal,
            state=LoopState.WAITING_EVENT,
            waiting_for=[RESULT_EVENT],
            owner=event.actor.actor_id,
            priority="HIGH",
            depends_on=[predecessor.loop_id] if predecessor else [],
            last_plan=f"等待 {candidate.item_key} 的结果",
            last_planned_at=self.as_of,
        )
        if self.session.get(WorkflowWaitRow, loop.loop_id) is not None:
            return
        self.loops.add(loop)
        self._attach_evidence(loop, original_plan)
        wait = WorkflowWaitRow(
            loop_id=loop.loop_id, item_key=candidate.item_key, not_before=event.event_time
        )
        self.session.add(wait)
        self.session.flush()
        initial_run = self._record_run(
            loop,
            event,
            "核对模型选择后保存待续办条件"
            if self.model_decision and event.event_type is EventType.NOTE_CREATED
            else "保存待续办条件",
            StopReason.WAITING_EXTERNAL_EVENT,
            previous_run=previous_run,
            include_model_call=event.event_type is EventType.NOTE_CREATED,
        )
        # Reconcile the records already received before the wait was registered.
        try:
            self._investigate_result(loop, wait)
        except ToolExecutionError as exc:
            if exc.code != "AMBIGUOUS_RESULT":
                raise
            # The plan must survive a conflicting retrospective search. Keep
            # the wait and make the diagnostic visible in its recorded run.
            run = self.session.get(AgentRunRow, initial_run)
            assert run is not None
            run.stop_reason = StopReason.CONFLICTED_EVIDENCE.value
            run.steps = [
                AgentStep(
                    step_id=_key("STEP", initial_run, exc.code),
                    kind=AgentStepKind.REASON,
                    reason=exc.code,
                    input_ref=event.event_id,
                ).model_dump(mode="json")
            ]

    def _scoped_waits(self, event: ClinicalEvent, state: LoopState):
        return (
            select(WorkflowWaitRow)
            .join(OpenLoopRow, OpenLoopRow.loop_id == WorkflowWaitRow.loop_id)
            .where(
                OpenLoopRow.patient_id == event.patient_id,
                OpenLoopRow.encounter_id == event.encounter_id,
                OpenLoopRow.state == state.value,
            )
            .order_by(WorkflowWaitRow.loop_id)
        )

    def _result_arrived(self, event: ClinicalEvent) -> None:
        item_key = event.payload.get("item_key")
        if not isinstance(item_key, str):
            return
        stmt = self._scoped_waits(event, LoopState.WAITING_EVENT).where(
            WorkflowWaitRow.item_key == item_key,
            WorkflowWaitRow.ready_event_id.is_(None),
        )
        for wait in self.session.scalars(stmt).all():
            if self._has_conflict(wait.loop_id):
                continue
            loop = self.loops.get(wait.loop_id)
            if loop is not None:
                self._investigate_result(loop, wait, event_id=event.event_id)

    def _has_conflict(self, loop_id: str) -> bool:
        return (
            self.session.scalar(
                select(AgentRunRow.run_id)
                .where(
                    AgentRunRow.loop_id == loop_id,
                    AgentRunRow.stop_reason == StopReason.CONFLICTED_EVIDENCE,
                )
                .limit(1)
            )
            is not None
        )

    def _investigate_result(
        self, loop: OpenLoop, wait: WorkflowWaitRow, *, event_id: str | None = None
    ) -> None:
        scope = InvestigationScope(
            patient_id=loop.patient_id,
            encounter_id=loop.encounter_id,
            item_key=wait.item_key,
            as_of=self.as_of,
        )
        if self.investigation_mode == "dynamic":
            trace, result, responses = DynamicInvestigator(self.tools).investigate(
                scope,
                goal=loop.goal,
                trigger_event_id=event_id,
                owner=loop.owner,
                loop_id=loop.loop_id,
            )
            if result is None:
                return
            evidence = self._attach_evidence(loop, result)
            run_id = self._record_run(
                loop,
                result,
                trace.summary or "动态多步工具调查",
                trace.stop_reason,
                calls=trace.tool_calls,
                steps=trace.steps,
                extra_payload={
                    "investigation_mode": "dynamic",
                    "investigation_outcome": trace.outcome,
                    "evidence_event_ids": trace.evidence_event_ids,
                    "budget_used": trace.budget_used,
                },
            )
        else:
            labs = self.tools.get_scoped_labs(scope)
            matching = [
                record
                for record in _required_records(labs)
                if event_id is None or record.event_id == event_id
            ]
            if event_id is None and len(matching) > 1:
                raise ToolExecutionError("AMBIGUOUS_RESULT")
            result = matching[0] if matching else None
            if result is None:
                if event_id is not None:
                    raise RuntimeError("TRIGGER_RESULT_NOT_VISIBLE")
                return
            notes = self.tools.get_scoped_progress_notes(scope, result_event_id=result.event_id)
            responses = _required_records(notes)
            evidence = self._attach_evidence(loop, result)
            run_id = self._record_run(
                loop,
                result,
                "核对检查结果与医生响应",
                StopReason.SUFFICIENT_EVIDENCE,
                calls=[
                    _tool_call(labs, result_id=result.event_id),
                    _tool_call(notes, target_id=result.event_id),
                ],
            )
        self._transition(loop, LoopState.RESULT_AVAILABLE, evidence, run_id)
        wait.ready_event_id = result.event_id
        wait.ready_evidence_id = evidence.evidence_id
        wait.ready_at = self.as_of
        self.session.flush()
        ready_loop = self.loops.get(loop.loop_id)
        assert ready_loop is not None
        self.loops.upsert(ready_loop.model_copy(update={"waiting_for": []}))
        for note in responses:
            note_job = self.session.get(WorkflowJobRow, note.event_id)
            if note_job is not None and note_job.status == "FAILED":
                continue
            acknowledgement = _acknowledgement(note)
            if acknowledgement is not None and acknowledgement.loop_id is None:
                # A result can satisfy several waits. A generic response cannot
                # silently select one (or close all of them); a loop ID is needed.
                candidates = self.session.scalars(
                    select(WorkflowWaitRow)
                    .join(OpenLoopRow, OpenLoopRow.loop_id == WorkflowWaitRow.loop_id)
                    .where(
                        OpenLoopRow.patient_id == loop.patient_id,
                        OpenLoopRow.encounter_id == loop.encounter_id,
                        OpenLoopRow.owner == note.actor.actor_id,
                        WorkflowWaitRow.item_key == wait.item_key,
                    )
                ).all()
                if len(candidates) > 1:
                    continue
            if acknowledgement is not None and self._confirm(
                ready_loop, wait, note, acknowledgement
            ):
                break

    def _response_arrived(self, event: ClinicalEvent) -> None:
        acknowledgement = _acknowledgement(event)
        if acknowledgement is None:
            return
        if acknowledgement.loop_id is None:
            result = self.events.get(acknowledgement.acknowledges_event_id)
            if result is not None and isinstance(result.payload.get("item_key"), str):
                candidates = self.session.scalars(
                    select(WorkflowWaitRow)
                    .join(OpenLoopRow, OpenLoopRow.loop_id == WorkflowWaitRow.loop_id)
                    .where(
                        OpenLoopRow.patient_id == event.patient_id,
                        OpenLoopRow.encounter_id == event.encounter_id,
                        OpenLoopRow.owner == event.actor.actor_id,
                        WorkflowWaitRow.item_key == result.payload["item_key"],
                    )
                ).all()
                if len(candidates) > 1:
                    raise ToolExecutionError("AMBIGUOUS_ACKNOWLEDGEMENT")
                if candidates and self._has_conflict(candidates[0].loop_id):
                    raise ToolExecutionError("ACKNOWLEDGEMENT_BLOCKED")
        stmt = self._scoped_waits(event, LoopState.RESULT_AVAILABLE).where(
            WorkflowWaitRow.ready_event_id == acknowledgement.acknowledges_event_id,
            OpenLoopRow.owner == event.actor.actor_id,
        )
        waits = self.session.scalars(stmt).all()
        if acknowledgement.loop_id is not None:
            waits = [wait for wait in waits if wait.loop_id == acknowledgement.loop_id]
            if not waits:
                if self._has_conflict(acknowledgement.loop_id):
                    raise ToolExecutionError("ACKNOWLEDGEMENT_BLOCKED")
                loop = self.loops.get(acknowledgement.loop_id)
                already_recorded = self.evidence.get(
                    _key("EVD", acknowledgement.loop_id, event.event_id)
                )
                if (
                    loop is not None
                    and loop.state is not LoopState.WAITING_EVENT
                    and not already_recorded
                ):
                    raise ToolExecutionError("ACKNOWLEDGEMENT_STALE")
        if len(waits) > 1:
            raise ToolExecutionError("AMBIGUOUS_ACKNOWLEDGEMENT")
        for wait in waits:
            loop = self.loops.get(wait.loop_id)
            if loop is not None:
                self._confirm(loop, wait, event, acknowledgement)

    def _confirm(
        self,
        loop: OpenLoop,
        wait: WorkflowWaitRow,
        note: ClinicalEvent,
        ack: ResultAcknowledgement,
    ) -> bool:
        if (
            ack.loop_id not in {None, loop.loop_id}
            or note.actor.actor_id != loop.owner
            or note.actor.role not in CLINICIAN_ROLES
            or (note.patient_id, note.encounter_id) != (loop.patient_id, loop.encounter_id)
            or ack.acknowledges_event_id != wait.ready_event_id
        ):
            return False
        result = self.events.get(ack.acknowledges_event_id)
        if result is None or note.event_time < result.event_time:
            return False

        if ack.next_item_key and not is_susceptibility_followup(wait.item_key, ack.next_item_key):
            raise ToolExecutionError("INVALID_FOLLOWUP")

        evidence = self._attach_evidence(loop, note)
        run_id = self._record_run(
            loop, note, "保存医生对本次结果的确认", StopReason.SUFFICIENT_EVIDENCE
        )
        self._transition(loop, LoopState.ACKNOWLEDGED, evidence, run_id, reviewer=note.actor)

        if ack.next_item_key:
            intent = self.intents.get(loop.intent_id)
            original = (
                self.events.get(intent.source_event_id)
                if intent and intent.source_event_id
                else None
            )
            if intent is None or original is None:
                raise RuntimeError("ORIGINAL_PLAN_NOT_FOUND")
            self._start_wait(
                intent,
                FollowupIntentCandidate(
                    item_key=ack.next_item_key, goal=ack.next_goal or "等待本次药敏结果"
                ),
                note,
                original_plan=original,
                predecessor=loop,
                previous_run=run_id,
            )
        return True

    def _attach_evidence(self, loop: OpenLoop, record: ClinicalEvent) -> EvidenceNode:
        if (record.patient_id, record.encounter_id) != (loop.patient_id, loop.encounter_id) or max(
            record.event_time, record.source_time, record.ingested_at
        ) > self.as_of:
            raise ValueError("Evidence is outside the current investigation")
        source = "LABS" if record.event_type is RESULT_EVENT else "NOTES"
        clinician_note = record.event_type is EventType.PROGRESS_NOTE_CREATED
        text = record.payload.get("text")
        node = EvidenceNode(
            evidence_id=_key("EVD", loop.loop_id, record.event_id),
            patient_id=record.patient_id,
            encounter_id=record.encounter_id,
            source_type=source,
            source_id=record.payload_ref,
            observed_at=record.event_time,
            claim=text
            if isinstance(text, str) and text.strip()
            else f"来源记录 {record.payload_ref}",
            provenance={
                "event_id": record.event_id,
                "mode": self.decision_mode,
                "model_name": self.model_name,
            },
            trust_level=TrustLevel.CLINICIAN_CONFIRMED
            if clinician_note
            else TrustLevel.SYSTEM_VERIFIED,
        )
        self.evidence.append(node, loop_id=loop.loop_id)
        return node

    def _transition(
        self,
        loop: OpenLoop,
        state: LoopState,
        evidence: EvidenceNode,
        run_id: str,
        *,
        reviewer: ActorRef | None = None,
    ) -> None:
        decision = Guard.apply(
            CandidateStateChange(loop.state, state, (evidence.evidence_id,), (evidence,)), reviewer
        )
        if not decision.allowed:
            raise PermissionError(decision.reason)
        self.loops.apply_transition(
            loop.loop_id,
            state,
            evidence_ids=[evidence.evidence_id],
            reviewer=reviewer,
            reason=f"evidence:{evidence.evidence_id}",
            source_run_id=run_id,
        )

    def _record_run(
        self,
        loop: OpenLoop,
        event: ClinicalEvent,
        reason: str,
        stop: StopReason,
        *,
        calls: list[ToolCall] | None = None,
        steps: list[AgentStep] | None = None,
        previous_run: str | None = None,
        include_model_call: bool = False,
        extra_payload: dict[str, object] | None = None,
    ) -> str:
        if previous_run is None:
            previous_run = self.session.scalar(
                select(AgentRunRow.run_id)
                .where(AgentRunRow.loop_id == loop.loop_id)
                .order_by(AgentRunRow.started_at.desc(), AgentRunRow.run_id.desc())
                .limit(1)
            )
        run_id = _key("RUN", loop.loop_id, event.event_id)
        tool_calls = calls or []
        recorded_steps = (
            steps
            if steps is not None
            else [
                AgentStep(
                    step_id=_key("STEP", run_id, call.tool_name),
                    kind=AgentStepKind.ACT,
                    tool_call=call,
                    reason=call.tool_name,
                    input_ref=event.event_id,
                    output_ref=call.result_ref,
                )
                for call in tool_calls
            ]
        )
        run = AgentRun(
            run_id=run_id,
            loop_id=loop.loop_id,
            intent_id=loop.intent_id,
            trigger_event_id=event.event_id,
            resumed_from_run_id=previous_run,
            plan=[reason],
            steps=recorded_steps,
            tool_calls=tool_calls,
            stop_reason=stop,
            finished_at=utcnow(),
        )
        self._save_run(run, include_model_call=include_model_call, extra_payload=extra_payload)
        AuditRepository(self.session).append(
            entity_type="open_loop",
            entity_id=loop.loop_id,
            action="demo_investigation",
            reason=reason,
            source_run_id=run_id,
            payload={
                "event_id": event.event_id,
                "mode": self.decision_mode,
                "investigation_mode": self.investigation_mode,
                "model_name": self.model_name,
            },
        )
        return run_id

    def _save_run(
        self,
        run: AgentRun,
        *,
        include_model_call: bool,
        extra_payload: dict[str, object] | None = None,
    ) -> None:
        self.runs.create(run)
        row = self.session.get(AgentRunRow, run.run_id)
        assert row is not None
        call = self.model_decision if include_model_call else None
        metadata = (
            []
            if call is None
            else [
                {
                    "call_id": call["call_id"],
                    "model_name": self.model_name,
                    "duration_ms": call["duration_ms"],
                    "input_tokens": call["input_tokens"],
                    "output_tokens": call["output_tokens"],
                }
            ]
        )
        row.payload = {
            **row.payload,
            "decision_mode": self.decision_mode,
            "investigation_mode": self.investigation_mode,
            "model_name": self.model_name,
            "model_calls": metadata,
            **(extra_payload or {}),
        }


def handle_event(
    session: Session,
    event: ClinicalEvent,
    *,
    investigation_mode: str | None = None,
) -> None:
    """Stage writes in the transaction owned by the persistent worker."""
    DemoWorkflow(
        session,
        session.get(WorkflowJobRow, event.event_id),
        investigation_mode=investigation_mode,
    ).handle(event)
