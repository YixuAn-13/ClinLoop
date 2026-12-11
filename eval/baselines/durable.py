"""Feed observable synthetic records through the actual SQLite Worker and handoff service."""

from __future__ import annotations

from functools import partial
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session

from apps.api.app.db import build_engine, session_scope
from apps.api.app.db_models import (
    AgentRunRow,
    ClinicalEventRow,
    Encounter,
    EvidenceNodeRow,
    HandoffReportRow,
    OpenLoopRow,
    WorkflowJobRow,
    WorkflowWaitRow,
)
from apps.api.app.repositories import (
    AgentRunRepository,
    ClinicalEventRepository,
    EvidenceRepository,
    FindingRepository,
    PatientRepository,
)
from apps.api.app.services.evidence_source_service import resolve_source_event
from apps.api.app.services.handoff_service import create_draft
from apps.api.app.testing import create_schema
from apps.worker.worker.demo_runtime import handle_event
from apps.worker.worker.jobs import enqueue_event, run_pending
from apps.worker.worker.providers import IntentDecisionProvider
from eval.config import ExperimentConfig
from eval.models import FindingPrediction, HandlerResult, HandoffPrediction, VisibleContext
from packages.contracts import ActorRef, ClinicalEvent, EventType, TrustLevel


def _adapt_event(event: ClinicalEvent, context: VisibleContext) -> ClinicalEvent:
    payload = dict(event.payload)
    actor = event.actor
    item = payload.get("item_id")
    if isinstance(item, str) and item:
        payload["item_key"] = item
    if event.event_type is EventType.LAB_RESULT_CREATED:
        actor = ActorRef(actor_id="SYN-LAB-SYSTEM", role="LAB_SYSTEM")
    if event.event_type is EventType.PROGRESS_NOTE_CREATED and payload.get("acknowledged") is True:
        candidates = {
            record.event_id
            for record in context.events
            if record.event_type is EventType.LAB_RESULT_CREATED
            and record.encounter_id == event.encounter_id
            and record.patient_id == event.patient_id
            and item
            and record.payload.get("item_id") == item
            and record.event_time <= event.event_time
        }
        if len(candidates) == 1:
            payload["acknowledges_event_id"] = candidates.pop()
    if event.event_type is EventType.HANDOFF_STARTED and "item_ids" in payload:
        payload["item_keys"] = payload["item_ids"]
    return event.model_copy(update={"payload": payload, "actor": actor})


def _source_refs(session: Session, evidence_ids: list[str]) -> list[str]:
    evidence = EvidenceRepository(session)
    refs = []
    for evidence_id in evidence_ids:
        node = evidence.get(evidence_id)
        event = (
            resolve_source_event(session, node) if node and "event_id" in node.provenance else None
        )
        if (
            node is not None
            and event is not None
            and node.patient_id == event.patient_id
            and node.encounter_id == event.encounter_id
            and node.source_id == event.payload_ref
            and node.observed_at == event.event_time
            and node.claim == event.payload.get("text")
            and node.trust_level in {TrustLevel.SYSTEM_VERIFIED, TrustLevel.CLINICIAN_CONFIRMED}
        ):
            refs.append(event.payload_ref)
        else:
            # Preserve unresolved citations so metrics count them as unsupported.
            refs.append(evidence_id)
    return list(dict.fromkeys(refs))


class DurableClinLoopAdapter:
    limitations = [
        "Isolated SQLite per case; original Worker jobs and handoff draft service.",
        "HTTP mode selects the tracked item at intake; gap checks and handoff remain deterministic.",
        "Cases supply observable structured stages, a deadline and an explicit handoff checkpoint.",
        "Results measure this synthetic corpus; no clinical effectiveness claim.",
    ]

    def __init__(
        self,
        config: ExperimentConfig | None = None,
        *,
        model_provider: IntentDecisionProvider | None = None,
    ) -> None:
        self.config = config or ExperimentConfig()
        if self.config.agent_provider == "http" and model_provider is None:
            raise ValueError("HTTP evaluation requires the Worker model provider")
        self.provider_kind = f"durable_{self.config.agent_provider}"
        self.model_provider = model_provider
        self._temporary: TemporaryDirectory | None = None
        self._engine: Engine | None = None
        self._seen_runs: set[str] = set()
        self._seen_findings: set[str] = set()
        self._seen_calls: set[str] = set()

    def _database(self) -> Engine:
        if self._engine is None:
            self._temporary = TemporaryDirectory(prefix="clinloop-eval-")
            path = Path(self._temporary.name) / "case.sqlite3"
            self._engine = build_engine(f"sqlite+pysqlite:///{path.as_posix()}")
            create_schema(self._engine)
        return self._engine

    def close(self) -> None:
        if self._engine is not None and self._temporary is not None:
            self._engine.dispose()
            self._temporary.cleanup()

    def handle_event(self, event: ClinicalEvent, context: VisibleContext) -> HandlerResult:
        engine = self._database()
        mapped = _adapt_event(event, context)
        with session_scope(engine) as session:
            PatientRepository(session).ensure(
                patient_id=event.patient_id,
                encounter_id=event.encounter_id,
                display_name=event.patient_id,
            )
            repo = ClinicalEventRepository(session)
            if not repo.exists(event.event_id):
                if (
                    self.config.agent_provider == "http"
                    and event.event_type is EventType.NOTE_CREATED
                ):
                    self._register_model_options(session, mapped)
                row = repo.add(mapped)
                row.created_at = context.available_at
                enqueue_event(
                    session,
                    event.event_id,
                    decision_mode=self.config.agent_provider,
                    model_name=self.model_provider.name if self.model_provider else None,
                )
        handoff_event = event.event_type is EventType.HANDOFF_STARTED
        if self.config.trigger_mode == "handoff" and not handoff_event:
            return HandlerResult()
        if not self.config.memory_enabled:
            with session_scope(engine) as session:
                session.execute(delete(WorkflowWaitRow))
                session.execute(delete(OpenLoopRow))
        handler = partial(handle_event, investigation_mode=self.config.tool_policy)
        while run_pending(engine, handler, model_provider=self.model_provider):
            pass
        with session_scope(engine) as session:
            output = self._observations(session, context)
            job = session.get(WorkflowJobRow, event.event_id)
            if handoff_event and job.status == "DONE":
                report = create_draft(session, event.patient_id, event.encounter_id, event.actor)
                output.handoff = HandoffPrediction(
                    patient_id=report.patient_id,
                    item_ids=[
                        wait.item_key
                        for loop_id in report.loop_ids
                        if (wait := session.get(WorkflowWaitRow, loop_id)) is not None
                    ],
                    evidence_ids=_source_refs(session, report.evidence_ids),
                    generated_at=context.as_of,
                )
            return output

    @staticmethod
    def _register_model_options(session: Session, event: ClinicalEvent) -> None:
        item = event.payload.pop("item_key")
        encounter = session.get(Encounter, event.encounter_id)
        candidates = [
            {
                "item_key": item,
                "label": "Follow up the laboratory item specified in this clinician note.",
            },
            {
                "item_key": f"{item}-DIST-URINE",
                "label": "Follow up an unrelated routine urine culture check.",
            },
            {
                "item_key": f"{item}-DIST-ELEC",
                "label": "Follow up an unrelated routine serum electrolyte panel.",
            },
            {
                "item_key": f"{item}-DIST-CXR",
                "label": "Follow up an unrelated chest radiograph imaging check.",
            },
        ]
        # Deterministic permutation so the target option is not fixed at index 0.
        options = sorted(
            candidates,
            key=lambda opt: sha256(f"{item}:{opt['item_key']}".encode()).hexdigest(),
        )
        encounter.payload = {**encounter.payload, "followup_options": options}
        event.payload["followup_options"] = options

    def _observations(self, session: Session, context: VisibleContext) -> HandlerResult:
        result = HandlerResult()
        for row in session.scalars(
            select(AgentRunRow).order_by(AgentRunRow.created_at, AgentRunRow.run_id)
        ):
            if row.run_id in self._seen_runs:
                continue
            run = AgentRunRepository._to_contract(row)
            result.runs.append(run)
            result.tool_calls.extend(run.tool_calls)
            self._seen_runs.add(run.run_id)
        for finding in FindingRepository(session).list_for_patient(context.patient_id):
            if finding.finding_id in self._seen_findings:
                continue
            wait = session.get(WorkflowWaitRow, finding.loop_id) if finding.loop_id else None
            if wait is None:
                raise ValueError("durable finding lacks an observable item reference")
            result.findings.append(
                FindingPrediction(
                    patient_id=finding.patient_id,
                    item_id=wait.item_key,
                    finding_type=finding.finding_type,
                    claim=finding.claim,
                    evidence_ids=_source_refs(session, finding.supporting_evidence),
                    detected_at=finding.detected_at,
                    searched_sources=finding.searched_sources,
                )
            )
            self._seen_findings.add(finding.finding_id)
        for job in session.scalars(
            select(WorkflowJobRow).order_by(WorkflowJobRow.created_at, WorkflowJobRow.event_id)
        ):
            call = job.model_decision or {}
            call_id = call.get("call_id")
            if call_id and call_id not in self._seen_calls:
                result.model_calls.append(
                    {
                        "call_id": call_id,
                        "event_id": job.event_id,
                        "model_name": job.model_name,
                        "status": call.get("state"),
                        "elapsed_ms": call.get("duration_ms"),
                        "input_tokens": call.get("input_tokens"),
                        "output_tokens": call.get("output_tokens"),
                        "error_code": job.last_error,
                    }
                )
                self._seen_calls.add(call_id)
        return result

    def final_states(self) -> dict[str, Any]:
        with session_scope(self._database()) as session:
            return {
                "recorded_event_ids": list(
                    session.scalars(
                        select(ClinicalEventRow.event_id).order_by(
                            ClinicalEventRow.created_at,
                            ClinicalEventRow.event_id,
                        )
                    )
                ),
                "loops": [
                    {"loop_id": row.loop_id, "state": row.state}
                    for row in session.scalars(select(OpenLoopRow).order_by(OpenLoopRow.loop_id))
                ],
                "evidence_ids": list(
                    session.scalars(
                        select(EvidenceNodeRow.evidence_id).order_by(EvidenceNodeRow.evidence_id)
                    )
                ),
                "jobs": [
                    {
                        "event_id": row.event_id,
                        "status": row.status,
                        "attempts": row.attempts,
                        "error_code": row.last_error,
                    }
                    for row in session.scalars(
                        select(WorkflowJobRow).order_by(WorkflowJobRow.event_id)
                    )
                ],
                "drafts": [
                    {
                        "handoff_id": row.handoff_id,
                        "status": row.status,
                        "loop_ids": row.loop_ids,
                        "evidence_ids": row.evidence_ids,
                    }
                    for row in session.scalars(
                        select(HandoffReportRow).order_by(HandoffReportRow.created_at)
                    )
                ],
            }
