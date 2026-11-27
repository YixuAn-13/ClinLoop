from __future__ import annotations

from typing import Any

from pydantic import ValidationError
from sqlalchemy import Select, select
from sqlalchemy.exc import SQLAlchemyError

from apps.api.app.db_models import ClinicalEventRow, Encounter
from apps.api.app.db_time import as_utc
from apps.api.app.repositories import (
    ClinicalEventRepository,
    EvidenceRepository,
    HandoffRepository,
    PatientRepository,
    event_row_to_contract,
)
from apps.mcp_server.mcp_server.tools import PatientNotFound
from packages.contracts import EventType
from packages.contracts.runtime import InvestigationScope, ToolObservation


def _tool_failure(tool_name: str, scope: InvestigationScope, error_code: str) -> ToolObservation:
    return ToolObservation(tool_name=tool_name, scope=scope, ok=False, error_code=error_code)


class RepositoryTools:
    def __init__(self, session) -> None:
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

    def _scope_exists(self, scope: InvestigationScope) -> bool:
        query = select(Encounter.encounter_id).where(
            Encounter.encounter_id == scope.encounter_id,
            Encounter.patient_id == scope.patient_id,
        )
        return self.session.scalar(query) is not None

    def _visible_event_query(
        self, scope: InvestigationScope, event_type: EventType
    ) -> Select[tuple[ClinicalEventRow]]:
        cutoff = as_utc(scope.as_of)
        return (
            select(ClinicalEventRow)
            .where(
                ClinicalEventRow.patient_id == scope.patient_id,
                ClinicalEventRow.encounter_id == scope.encounter_id,
                ClinicalEventRow.event_type == event_type.value,
                ClinicalEventRow.event_time <= cutoff,
                ClinicalEventRow.source_time <= cutoff,
                ClinicalEventRow.created_at <= cutoff,
            )
            .order_by(ClinicalEventRow.event_time.asc(), ClinicalEventRow.event_id.asc())
        )

    def get_scoped_labs(self, scope: InvestigationScope) -> ToolObservation:
        tool_name = "get_scoped_labs"
        try:
            if not self._scope_exists(scope):
                return _tool_failure(tool_name, scope, "UNKNOWN_SCOPE")
            query = self._visible_event_query(scope, EventType.LAB_RESULT_CREATED).where(
                ClinicalEventRow.actor_role.in_(("LABORATORY", "LAB_SYSTEM")),
            )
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

    def get_scoped_progress_notes(
        self, scope: InvestigationScope, *, result_event_id: str
    ) -> ToolObservation:
        tool_name = "get_scoped_progress_notes"
        try:
            if not self._scope_exists(scope):
                return _tool_failure(tool_name, scope, "UNKNOWN_SCOPE")
            result_query = self._visible_event_query(scope, EventType.LAB_RESULT_CREATED).where(
                ClinicalEventRow.event_id == result_event_id,
                ClinicalEventRow.actor_role.in_(("LABORATORY", "LAB_SYSTEM")),
            )
            result = self.session.scalar(result_query)
            if result is None or (result.payload or {}).get("item_key") != scope.item_key:
                return _tool_failure(tool_name, scope, "RESULT_NOT_VISIBLE")

            notes_query = self._visible_event_query(scope, EventType.PROGRESS_NOTE_CREATED).where(
                ClinicalEventRow.actor_role.in_(("PHYSICIAN", "CLINICIAN")),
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
