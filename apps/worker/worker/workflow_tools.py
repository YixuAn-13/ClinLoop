"""Use independent MCP reads with evidence verified against the event store."""

from __future__ import annotations

import asyncio
from urllib.parse import urlsplit

from sqlalchemy.orm import Session

from apps.api.app.repositories import ClinicalEventRepository
from apps.api.app.settings import get_settings
from apps.mcp_server.mcp_server.adapters import RepositoryTools
from apps.worker.worker.mcp_client import MCPToolGateway
from packages.contracts import EventType
from packages.contracts.runtime import InvestigationScope, ToolExecutionError, ToolObservation


class NetworkWorkflowTools:
    def __init__(self, endpoint: str, session: Session) -> None:
        address = urlsplit(endpoint)
        if (
            address.scheme not in {"http", "https"}
            or address.hostname not in {"localhost", "127.0.0.1", "::1", "mcp"}
            or address.path != "/mcp"
            or address.username is not None
            or address.password is not None
            or address.query
            or address.fragment
        ):
            raise ToolExecutionError("MCP_ENDPOINT_INVALID")
        self.gateway = MCPToolGateway(endpoint)
        self.events = ClinicalEventRepository(session)

    def _lookup(self, name: str, arguments: dict, scope: InvestigationScope) -> ToolObservation:
        observation = asyncio.run(self.gateway.call(name, arguments, scope))
        if observation.ok and any(
            self.events.get(record.event_id) != record for record in observation.records
        ):
            raise ToolExecutionError("MCP_SOURCE_MISMATCH")
        return observation

    def get_scoped_labs(self, scope: InvestigationScope) -> ToolObservation:
        observation = self._lookup("get_labs", {}, scope)
        if any(
            record.event_type is not EventType.LAB_RESULT_CREATED
            or record.actor.role not in {"LABORATORY", "LAB_SYSTEM"}
            for record in observation.records
        ):
            raise ToolExecutionError("MCP_SOURCE_MISMATCH")
        return observation

    def _scoped_event_type(
        self, name: str, scope: InvestigationScope, event_type: EventType
    ) -> ToolObservation:
        observation = self._lookup(name, {}, scope)
        if any(
            record.event_type is not event_type or record.payload.get("item_key") != scope.item_key
            for record in observation.records
        ):
            raise ToolExecutionError("MCP_SOURCE_MISMATCH")
        return observation

    def get_scoped_orders(self, scope: InvestigationScope) -> ToolObservation:
        return self._scoped_event_type("get_orders", scope, EventType.ORDER_UPDATED)

    def get_scoped_consults(self, scope: InvestigationScope) -> ToolObservation:
        return self._scoped_event_type("get_consults", scope, EventType.CONSULT_NOTE_CREATED)

    def get_scoped_progress_notes(
        self, scope: InvestigationScope, *, result_event_id: str
    ) -> ToolObservation:
        observation = self._lookup(
            "get_progress_notes", {"result_event_id": result_event_id}, scope
        )
        if any(
            record.event_type is not EventType.PROGRESS_NOTE_CREATED
            or record.actor.role not in {"PHYSICIAN", "CLINICIAN"}
            or record.payload.get("acknowledges_event_id") != result_event_id
            for record in observation.records
        ):
            raise ToolExecutionError("MCP_SOURCE_MISMATCH")
        return observation


def workflow_tools(session: Session) -> RepositoryTools | NetworkWorkflowTools:
    endpoint = get_settings().clinloop_mcp_endpoint.strip()
    return NetworkWorkflowTools(endpoint, session) if endpoint else RepositoryTools(session)
