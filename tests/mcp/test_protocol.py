from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any

import pytest
from mcp import Client
from sqlalchemy import select

from apps.api.app.db import build_engine, session_scope
from apps.api.app.db_models import AuditLogRow, ClinicalEventRow, FindingRow, HandoffReportRow
from apps.api.app.repositories import ClinicalEventRepository, PatientRepository
from apps.api.app.testing import create_schema
from apps.mcp_server.mcp_server.tools import READ_TOOLS
from packages.contracts import ActorRef, ClinicalEvent, EventType, utcnow
from packages.contracts.runtime import InvestigationScope


@pytest.fixture(scope="module")
def services(tmp_path_factory) -> Iterator[tuple[str, InvestigationScope, str]]:
    temp = tmp_path_factory.mktemp("mcp-protocol")
    database_url = f"sqlite+pysqlite:///{(temp / 'mcp.sqlite3').as_posix()}"
    engine = build_engine(database_url)
    create_schema(engine)
    cutoff = utcnow() + timedelta(minutes=1)
    scope = InvestigationScope(patient_id="P-A", encounter_id="ENC-A", item_key="S-1", as_of=cutoff)
    with session_scope(engine) as session:
        for patient, encounter in [("P-A", "ENC-A"), ("P-A", "ENC-OLD"), ("P-B", "ENC-B")]:
            PatientRepository(session).ensure(
                patient_id=patient, encounter_id=encounter, display_name=patient
            )

        def save_event(
            event_id: str,
            *,
            encounter: str = "ENC-A",
            kind: EventType = EventType.LAB_RESULT_CREATED,
            role: str = "LAB_SYSTEM",
            payload: dict[str, str] | None = None,
            source_time: datetime = cutoff,
            received_at: datetime = cutoff,
        ) -> None:
            row = ClinicalEventRepository(session).add(
                ClinicalEvent(
                    event_id=event_id,
                    patient_id="P-A",
                    encounter_id=encounter,
                    event_type=kind,
                    event_time=cutoff,
                    source_time=source_time,
                    actor=ActorRef(actor_id=f"actor-{role}", role=role),
                    payload_ref=f"SOURCE-{event_id}",
                    payload=payload if payload is not None else {"item_key": "S-1"},
                )
            )
            row.created_at = received_at

        save_event("LAB-S-1")
        save_event("LAB-S-2", payload={"item_key": "S-2"})
        save_event("LAB-OLD", encounter="ENC-OLD")
        save_event("LAB-FUTURE", source_time=cutoff + timedelta(seconds=1))
        save_event("LAB-LATE", received_at=cutoff + timedelta(seconds=1))
        save_event("LAB-SPOOF", role="PHYSICIAN")
        for kind in (EventType.ORDER_UPDATED, EventType.CONSULT_NOTE_CREATED):
            save_event(f"{kind.value}-visible", kind=kind, role="PHYSICIAN")
            save_event(f"{kind.value}-old", kind=kind, role="PHYSICIAN", encounter="ENC-OLD")
            save_event(
                f"{kind.value}-late",
                kind=kind,
                role="PHYSICIAN",
                received_at=cutoff + timedelta(seconds=1),
            )
        for item in ("S-1", "S-2"):
            save_event(
                f"NOTE-{item}",
                kind=EventType.PROGRESS_NOTE_CREATED,
                role="PHYSICIAN",
                payload={"acknowledges_event_id": f"LAB-{item}"},
            )
    engine.dispose()

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    log = temp / "server.log"
    with log.open("wb") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "apps.mcp_server.mcp_server.server", "--port", str(port)],
            env={**os.environ, "DATABASE_URL": database_url},
            stdout=output,
            stderr=output,
        )
        try:
            deadline = time.monotonic() + 12
            while process.poll() is None and time.monotonic() < deadline:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                        break
                except OSError:
                    time.sleep(0.05)
            else:
                pytest.fail(f"MCP server failed to start:\n{log.read_text(encoding='utf-8')}")
            yield f"http://127.0.0.1:{port}/mcp", scope, database_url
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


@pytest.mark.parametrize(
    ("method", "expected"),
    [
        ("get_scoped_orders", "ORDER_UPDATED-visible"),
        ("get_scoped_consults", "CONSULT_NOTE_CREATED-visible"),
    ],
)
def test_network_and_repository_reads_agree(services, method, expected):
    from apps.mcp_server.mcp_server.adapters import RepositoryTools
    from apps.worker.worker.workflow_tools import NetworkWorkflowTools

    endpoint, scope, database_url = services
    engine = build_engine(database_url)
    try:
        with session_scope(engine) as session:
            local = getattr(RepositoryTools(session), method)(scope)
            network = getattr(NetworkWorkflowTools(endpoint, session), method)(scope)
            assert network.model_dump(exclude={"call_id"}) == local.model_dump()
            assert [record.event_id for record in network.records] == [expected]
    finally:
        engine.dispose()


async def test_mcp_client_can_initialize_list_and_call(services) -> None:
    endpoint, scope, _ = services
    async with Client(endpoint, mode="legacy") as client:
        assert client.protocol_version
        listed = await client.list_tools()
        assert {tool.name for tool in listed.tools} == set(READ_TOOLS)
        assert all(tool.annotations.read_only_hint for tool in listed.tools)
        response = await client.call_tool("get_labs", scope.model_dump(mode="json"))
    assert not response.is_error
    observed = response.structured_content
    assert observed["ok"] is True
    assert observed["searched_sources"] == ["LABS"]
    assert [(record["event_id"], record["payload_ref"]) for record in observed["records"]] == [
        ("LAB-S-1", "SOURCE-LAB-S-1")
    ]


async def test_worker_gateway_preserves_scope_and_explicit_failures(services) -> None:
    from apps.worker.worker.mcp_client import MCPToolGateway

    endpoint, scope, _ = services
    gateway = MCPToolGateway(endpoint)
    specs = {tool.name: tool for tool in await gateway.list_tools()}
    assert set(specs) == set(READ_TOOLS)
    assert "patient_id" not in specs["get_labs"].input_schema["properties"]

    notes = await gateway.call("get_progress_notes", {"result_event_id": "LAB-S-1"}, scope)
    assert notes.scope == scope and notes.ok
    assert [record.event_id for record in notes.records] == ["NOTE-S-1"]
    denied = await gateway.call("get_progress_notes", {"result_event_id": "LAB-S-2"}, scope)
    assert not denied.ok and denied.error_code == "RESULT_NOT_VISIBLE"
    assert notes.call_id and denied.call_id and notes.call_id != denied.call_id

    forged = await gateway.call("get_labs", {"encounter_id": "ENC-OLD"}, scope)
    assert not forged.ok and forged.error_code == "INVALID_TOOL_ARGUMENTS"
    rejected_write = await gateway.call("record_review_decision", {}, scope)
    assert not rejected_write.ok and rejected_write.error_code == "UNKNOWN_TOOL"
    for patient_id in ("P-B", "ABSENT"):
        wrong_patient = scope.model_copy(update={"patient_id": patient_id})
        unknown = await gateway.call("get_labs", {}, wrong_patient)
        assert not unknown.ok and unknown.error_code == "UNKNOWN_SCOPE"
        assert not unknown.records and not unknown.searched_sources


async def test_worker_gateway_surfaces_connection_failure(services) -> None:
    from apps.worker.worker.mcp_client import MCPToolGateway

    _, scope, _ = services
    with socket.socket() as unavailable:
        unavailable.bind(("127.0.0.1", 0))
        port = unavailable.getsockname()[1]
        gateway = MCPToolGateway(f"http://127.0.0.1:{port}/mcp", timeout_seconds=0.5)
        failed = await gateway.call("get_labs", {}, scope)
        assert not failed.ok and failed.error_code == "MCP_UNAVAILABLE"
        assert not failed.records and not failed.searched_sources
        with pytest.raises(RuntimeError, match="MCP_UNAVAILABLE"):
            await gateway.list_tools()


async def test_mcp_reads_do_not_mutate_rows_and_allow_encounter_wide_calls(services) -> None:
    endpoint, scope, database_url = services
    engine = build_engine(database_url)
    tables = (ClinicalEventRow, FindingRow, HandoffReportRow, AuditLogRow)

    def snapshot() -> list[list[Any]]:
        with session_scope(engine) as session:
            return [session.execute(select(row.__table__)).all() for row in tables]

    try:
        before = snapshot()
        async with Client(endpoint) as client:
            scope_args = scope.model_dump(mode="json", exclude={"item_key"})
            for name in READ_TOOLS:
                reply = await client.call_tool(name, scope_args)
                assert not reply.is_error, name
                assert reply.structured_content["ok"], name
                if name == "get_labs":
                    assert [item["event_id"] for item in reply.structured_content["records"]] == [
                        "LAB-S-1",
                        "LAB-S-2",
                    ]
        assert snapshot() == before
    finally:
        engine.dispose()
