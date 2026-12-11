from __future__ import annotations

from datetime import timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import Select, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from apps.api.app.db_models import ClinicalEventRow, Encounter
from apps.api.app.db_time import as_utc
from apps.api.app.repositories import (
    ClinicalEventRepository,
    EvidenceRepository,
    HandoffRepository,
    PatientRepository,
    event_row_to_contract,
)
from apps.mcp_server.mcp_server.schemas import MCPReadResult, MCPReadScope, ReadError
from apps.mcp_server.mcp_server.tools import READ_TOOLS, PatientNotFound, ToolRegistry
from packages.contracts import EventType
from packages.contracts.runtime import InvestigationScope, ToolObservation

_LAB_ROLES = ("LABORATORY", "LAB_SYSTEM")
_CLINICIAN_ROLES = ("PHYSICIAN", "CLINICIAN")

# The remote API provides original source events for these views.
_EVENT_VIEWS: dict[str, tuple[str, tuple[EventType, ...]]] = {
    "get_recent_events": ("CLINICAL_EVENTS", tuple(EventType)),
    "get_orders": ("ORDERS", (EventType.ORDER_UPDATED,)),
    "get_labs": ("LABS", (EventType.LAB_RESULT_CREATED,)),
    "get_consults": ("CONSULTS", (EventType.CONSULT_NOTE_CREATED,)),
    "get_progress_notes": ("NOTES", (EventType.NOTE_CREATED, EventType.PROGRESS_NOTE_CREATED)),
    "get_handoff": ("HANDOFF", (EventType.HANDOFF_STARTED,)),
    "get_patient_evidence": ("PATIENT_EVIDENCE", (EventType.PATIENT_EVIDENCE_SUBMITTED,)),
}


def build_registry(session: Session) -> ToolRegistry:
    adapter = RepositoryTools(session)
    registry = ToolRegistry()
    for name in READ_TOOLS:
        registry.register(name, getattr(adapter, name))
    registry.register("record_review_decision", adapter.record_review_decision)
    registry.register("seal_handoff_report", adapter.seal_handoff_report)
    return registry


def _read_failure(name: str, scope: MCPReadScope, code: ReadError) -> MCPReadResult:
    return MCPReadResult(tool_name=name, scope=scope, ok=False, error_code=code)


def _tool_failure(tool_name: str, scope: InvestigationScope, error_code: str) -> ToolObservation:
    return ToolObservation(tool_name=tool_name, scope=scope, ok=False, error_code=error_code)


class RepositoryTools:
    def __init__(self, session: Session) -> None:
        self.session = session

    def _check(self, patient_id: str) -> None:
        if not PatientRepository(self.session).exists(patient_id):
            raise PatientNotFound(patient_id)

    def get_patient_snapshot(self, *, patient_id: str) -> dict[str, Any]:
        self._check(patient_id)
        return {"patient_id": patient_id}

    def get_recent_events(self, *, patient_id: str, hours: int = 24) -> list[dict[str, Any]]:
        self._check(patient_id)
        return [
            event.model_dump(mode="json")
            for event in ClinicalEventRepository(self.session).timeline(patient_id, hours=hours)
        ]

    def get_patient_evidence(self, *, patient_id: str) -> list[dict[str, Any]]:
        self._check(patient_id)
        return [
            node.model_dump(mode="json")
            for node in EvidenceRepository(self.session).list_for_patient(patient_id)
        ]

    def _event_view(
        self,
        *,
        patient_id: str,
        event_types: set[EventType],
        hours: int = 720,
    ) -> list[dict[str, Any]]:
        self._check(patient_id)
        events = ClinicalEventRepository(self.session).timeline(patient_id, hours=hours)
        return [
            event.model_dump(mode="json") for event in events if event.event_type in event_types
        ]

    def get_orders(self, *, patient_id: str, hours: int = 720) -> list[dict[str, Any]]:
        return self._event_view(
            patient_id=patient_id,
            event_types={EventType.ORDER_UPDATED},
            hours=hours,
        )

    def get_labs(self, *, patient_id: str, hours: int = 720) -> list[dict[str, Any]]:
        return self._event_view(
            patient_id=patient_id,
            event_types={EventType.LAB_RESULT_CREATED},
            hours=hours,
        )

    def get_consults(self, *, patient_id: str, hours: int = 720) -> list[dict[str, Any]]:
        return self._event_view(
            patient_id=patient_id,
            event_types={EventType.CONSULT_NOTE_CREATED},
            hours=hours,
        )

    def get_progress_notes(self, *, patient_id: str, hours: int = 720) -> list[dict[str, Any]]:
        return self._event_view(
            patient_id=patient_id,
            event_types={EventType.NOTE_CREATED, EventType.PROGRESS_NOTE_CREATED},
            hours=hours,
        )

    def _scope_exists(self, scope: InvestigationScope | MCPReadScope) -> bool:
        query = select(Encounter.encounter_id).where(
            Encounter.encounter_id == scope.encounter_id,
            Encounter.patient_id == scope.patient_id,
        )
        return self.session.scalar(query) is not None

    def _visible_event_query(
        self, scope: InvestigationScope | MCPReadScope, *event_types: EventType
    ) -> Select[tuple[ClinicalEventRow]]:
        cutoff = as_utc(scope.as_of)
        return (
            select(ClinicalEventRow)
            .where(
                ClinicalEventRow.patient_id == scope.patient_id,
                ClinicalEventRow.encounter_id == scope.encounter_id,
                ClinicalEventRow.event_type.in_(event_types),
                ClinicalEventRow.event_time <= cutoff,
                ClinicalEventRow.source_time <= cutoff,
                ClinicalEventRow.created_at <= cutoff,
            )
            .order_by(ClinicalEventRow.event_time.asc(), ClinicalEventRow.event_id.asc())
        )

    def _lab_query(
        self, scope: InvestigationScope | MCPReadScope
    ) -> Select[tuple[ClinicalEventRow]]:
        return self._visible_event_query(scope, EventType.LAB_RESULT_CREATED).where(
            ClinicalEventRow.actor_role.in_(_LAB_ROLES)
        )

    def read_scoped(
        self,
        name: str,
        scope: MCPReadScope,
        *,
        hours: int | None = None,
        result_event_id: str | None = None,
    ) -> MCPReadResult:
        try:
            if not self._scope_exists(scope):
                return _read_failure(name, scope, "UNKNOWN_SCOPE")
            if name == "get_patient_snapshot":
                return MCPReadResult(
                    tool_name=name, scope=scope, searched_sources=["ENCOUNTERS"], ok=True
                )

            source, event_types = _EVENT_VIEWS[name]
            window = hours if hours is not None else (24 if name == "get_recent_events" else 720)
            starts_at = as_utc(scope.as_of) - timedelta(hours=window)
            query = (
                self._lab_query(scope)
                if name == "get_labs"
                else self._visible_event_query(scope, *event_types)
            )
            query = query.where(ClinicalEventRow.event_time >= starts_at)
            sources = [source]
            lab_ids: set[str] = set()

            if name == "get_progress_notes" and (result_event_id or scope.item_key):
                lab_query = self._lab_query(scope)
                if result_event_id:
                    lab_query = lab_query.where(ClinicalEventRow.event_id == result_event_id)
                lab_ids = {
                    row.event_id
                    for row in self.session.scalars(lab_query)
                    if scope.item_key is None
                    or (row.payload or {}).get("item_key") == scope.item_key
                }
                if result_event_id and result_event_id not in lab_ids:
                    return _read_failure(name, scope, "RESULT_NOT_VISIBLE")
                if result_event_id:
                    query = query.where(
                        ClinicalEventRow.event_type == EventType.PROGRESS_NOTE_CREATED,
                        ClinicalEventRow.actor_role.in_(_CLINICIAN_ROLES),
                    )
                sources.insert(0, "LABS")

            records = [
                event_row_to_contract(row)
                for row in self.session.scalars(query)
                if self._matches_read_item(name, row, scope.item_key, result_event_id, lab_ids)
            ]
            return MCPReadResult(
                tool_name=name, scope=scope, records=records, searched_sources=sources, ok=True
            )
        except (SQLAlchemyError, ValidationError, OverflowError):
            return _read_failure(name, scope, "QUERY_FAILED")

    @staticmethod
    def _matches_read_item(
        name: str,
        row: ClinicalEventRow,
        item_key: str | None,
        result_event_id: str | None,
        lab_ids: set[str],
    ) -> bool:
        payload = row.payload or {}
        if name == "get_progress_notes" and (result_event_id or item_key):
            reference = payload.get("acknowledges_event_id")
            if result_event_id or reference is not None:
                return isinstance(reference, str) and reference in lab_ids
        return item_key is None or name == "get_handoff" or payload.get("item_key") == item_key

    def get_scoped_labs(self, scope: InvestigationScope) -> ToolObservation:
        tool_name = "get_scoped_labs"
        try:
            if not self._scope_exists(scope):
                return _tool_failure(tool_name, scope, "UNKNOWN_SCOPE")
            query = self._lab_query(scope)
            records = [
                event_row_to_contract(row)
                for row in self.session.scalars(query)
                if (row.payload or {}).get("item_key") == scope.item_key
            ]
        except (SQLAlchemyError, ValidationError):
            return _tool_failure(tool_name, scope, "QUERY_FAILED")
        return ToolObservation(
            tool_name=tool_name, scope=scope, records=records, searched_sources=["LABS"], ok=True
        )

    def _observe_read(self, name: str, scope: InvestigationScope) -> ToolObservation:
        result = self.read_scoped(name, MCPReadScope.model_validate(scope.model_dump()))
        return ToolObservation(
            tool_name=name,
            scope=scope,
            records=result.records,
            searched_sources=result.searched_sources,
            ok=result.ok,
            error_code=result.error_code,
        )

    def get_scoped_orders(self, scope: InvestigationScope) -> ToolObservation:
        return self._observe_read("get_orders", scope)

    def get_scoped_consults(self, scope: InvestigationScope) -> ToolObservation:
        return self._observe_read("get_consults", scope)

    def get_scoped_progress_notes(
        self, scope: InvestigationScope, *, result_event_id: str
    ) -> ToolObservation:
        tool_name = "get_scoped_progress_notes"
        try:
            if not self._scope_exists(scope):
                return _tool_failure(tool_name, scope, "UNKNOWN_SCOPE")
            result_query = self._lab_query(scope).where(
                ClinicalEventRow.event_id == result_event_id,
            )
            result = self.session.scalar(result_query)
            if result is None or (result.payload or {}).get("item_key") != scope.item_key:
                return _tool_failure(tool_name, scope, "RESULT_NOT_VISIBLE")

            notes_query = self._visible_event_query(scope, EventType.PROGRESS_NOTE_CREATED).where(
                ClinicalEventRow.actor_role.in_(_CLINICIAN_ROLES),
            )
            records = [
                event_row_to_contract(row)
                for row in self.session.scalars(notes_query)
                if (row.payload or {}).get("acknowledges_event_id") == result_event_id
            ]
        except (SQLAlchemyError, ValidationError):
            return _tool_failure(tool_name, scope, "QUERY_FAILED")
        return ToolObservation(
            tool_name=tool_name, scope=scope, records=records, searched_sources=["NOTES"], ok=True
        )

    def get_handoff(self, *, patient_id: str) -> dict[str, Any] | None:
        self._check(patient_id)
        reports = HandoffRepository(self.session).list_for_patient(patient_id)
        return reports[-1].model_dump(mode="json") if reports else None

    def record_review_decision(self, **kwargs):
        from apps.api.app.services.review_service import review_finding
        from packages.contracts import ActorRef, ReviewAction

        return review_finding(
            self.session,
            kwargs["finding_id"],
            ReviewAction(kwargs["action"]),
            ActorRef(actor_id=kwargs.get("reviewer_id", "MCP"), role="PHYSICIAN"),
            kwargs.get("reason"),
        )

    def seal_handoff_report(self, **kwargs):
        from apps.api.app.services.handoff_service import seal_handoff
        from packages.contracts import ActorRef

        return seal_handoff(
            self.session,
            kwargs["handoff_id"],
            ActorRef(actor_id=kwargs.get("reviewer_id", "MCP"), role="PHYSICIAN"),
        )
