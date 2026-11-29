"""Serve the read-only clinical sources over MCP Streamable HTTP."""

from __future__ import annotations

import argparse

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from sqlalchemy import Engine

from apps.api.app.db import build_engine, session_factory
from apps.mcp_server.mcp_server.adapters import RepositoryTools, build_registry
from apps.mcp_server.mcp_server.schemas import MCPReadResult, MCPReadScope, ReadHours
from apps.mcp_server.mcp_server.tools import READ_ARGUMENTS, READ_TOOLS
from packages.contracts.models import AwareDatetime
from packages.contracts.runtime import ItemKey, RecordID

__all__ = ["build_mcp_server", "build_registry"]

_DESCRIPTIONS = {
    "get_patient_snapshot": "Confirm the patient and encounter recorded in the clinical database.",
    "get_recent_events": "Read original clinical events in the encounter. Defaults to the last 24 hours.",
    "get_orders": "Read source order updates for the encounter and optional item key.",
    "get_labs": "Read source laboratory results for the encounter and optional specimen or item key.",
    "get_consults": "Read source consultation notes for the encounter and optional item key.",
    "get_progress_notes": "Read clinical notes or responses to a visible laboratory result in scope.",
    "get_handoff": "Read the source handoff start events for the encounter.",
    "get_patient_evidence": "Read original evidence submission events for the encounter and optional item key.",
}


def build_mcp_server(engine: Engine) -> MCPServer:
    server = MCPServer("ClinLoop Read Tools")
    sessions = session_factory(engine)

    def scoped_reader(name: str):
        def read(
            patient_id: RecordID,
            encounter_id: RecordID,
            as_of: AwareDatetime,
            item_key: ItemKey | None = None,
            hours: ReadHours | None = None,
            result_event_id: RecordID | None = None,
        ) -> MCPReadResult:
            scope = MCPReadScope(
                patient_id=patient_id, encounter_id=encounter_id, as_of=as_of, item_key=item_key
            )
            optional = {"hours": hours, "result_event_id": result_event_id}
            if any(
                value is not None and key not in READ_ARGUMENTS[name]
                for key, value in optional.items()
            ):
                return MCPReadResult(
                    tool_name=name, scope=scope, ok=False, error_code="INVALID_TOOL_ARGUMENTS"
                )
            with sessions() as session:
                return RepositoryTools(session).read_scoped(
                    name, scope, hours=hours, result_event_id=result_event_id
                )

        return read

    for name in READ_TOOLS:
        server.add_tool(
            scoped_reader(name),
            name=name,
            description=_DESCRIPTIONS[name],
            annotations=ToolAnnotations(
                read_only_hint=True, destructive_hint=False, open_world_hint=False
            ),
            structured_output=True,
        )
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local ClinLoop read-only MCP service.")
    parser.add_argument("--host", default="127.0.0.1", choices=("127.0.0.1", "localhost", "::1"))
    parser.add_argument("--port", default=8001, type=int)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")

    engine = build_engine()
    try:
        build_mcp_server(engine).run(
            "streamable-http",
            host=args.host,
            port=args.port,
            json_response=True,
            stateless_http=True,
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
