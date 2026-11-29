"""Async Worker client for the independent MCP read service."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

from mcp import Client
from pydantic import TypeAdapter, ValidationError

from apps.mcp_server.mcp_server.schemas import MCPReadResult, ReadHours
from apps.mcp_server.mcp_server.tools import READ_ARGUMENTS, READ_TOOLS
from packages.contracts.models import StrictModel
from packages.contracts.runtime import InvestigationScope, RecordID, ToolObservation

_HOURS = TypeAdapter(ReadHours)
_RECORD_ID = TypeAdapter(RecordID)


class ToolSpec(StrictModel):
    name: str
    description: str
    input_schema: dict[str, Any]


class MCPToolObservation(ToolObservation):
    call_id: str


class MCPToolGateway:
    def __init__(self, endpoint: str, *, timeout_seconds: float = 5.0) -> None:
        self.endpoint = endpoint
        self.timeout_seconds = timeout_seconds

    async def list_tools(self) -> list[ToolSpec]:
        try:
            async with asyncio.timeout(self.timeout_seconds), Client(self.endpoint) as client:
                result = await client.list_tools()
        except Exception:
            raise RuntimeError("MCP_UNAVAILABLE") from None
        return [
            ToolSpec(
                name=tool.name,
                description=tool.description or "",
                input_schema={
                    "type": "object",
                    "properties": {
                        key: schema
                        for key, schema in tool.input_schema.get("properties", {}).items()
                        if key in READ_ARGUMENTS[tool.name]
                    },
                    "additionalProperties": False,
                },
            )
            for tool in result.tools
            if tool.name in READ_TOOLS
        ]

    async def call(
        self, name: str, arguments: dict[str, Any], scope: InvestigationScope
    ) -> MCPToolObservation:
        call_id = str(uuid4())

        def failure(code: str) -> MCPToolObservation:
            return MCPToolObservation(
                tool_name=name, scope=scope, ok=False, error_code=code, call_id=call_id
            )

        if name not in READ_ARGUMENTS:
            return failure("UNKNOWN_TOOL")
        if arguments.keys() - READ_ARGUMENTS[name]:
            return failure("INVALID_TOOL_ARGUMENTS")
        try:
            if "hours" in arguments:
                _HOURS.validate_python(arguments["hours"])
            if "result_event_id" in arguments:
                _RECORD_ID.validate_python(arguments["result_event_id"])
        except ValidationError:
            return failure("INVALID_TOOL_ARGUMENTS")

        try:
            async with asyncio.timeout(self.timeout_seconds), Client(self.endpoint) as client:
                result = await client.call_tool(
                    name, {**arguments, **scope.model_dump(mode="json")}
                )
        except Exception:
            return failure("MCP_UNAVAILABLE")
        if result.is_error:
            return failure("TOOL_QUERY_FAILED")

        try:
            observed = MCPReadResult.model_validate(result.structured_content)
            if observed.tool_name != name or observed.scope.model_dump() != scope.model_dump():
                return failure("MCP_SCOPE_MISMATCH")
            if any(
                record.patient_id != scope.patient_id
                or record.encounter_id != scope.encounter_id
                or max(record.event_time, record.source_time, record.ingested_at) > scope.as_of
                or (name == "get_labs" and record.payload.get("item_key") != scope.item_key)
                for record in observed.records
            ):
                return failure("MCP_SCOPE_MISMATCH")
            return MCPToolObservation(
                tool_name=name,
                scope=scope,
                records=observed.records,
                searched_sources=observed.searched_sources,
                ok=observed.ok,
                error_code=observed.error_code,
                call_id=call_id,
            )
        except ValidationError:
            return failure("MCP_INVALID_RESPONSE")
