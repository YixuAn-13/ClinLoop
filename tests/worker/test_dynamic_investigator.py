"""Tests for V2.0 X1 bounded dynamic multi-step tool investigation."""

from __future__ import annotations

import json
from datetime import timedelta

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.app.db import build_engine, session_scope
from apps.api.app.db_models import AgentRunRow, OpenLoopRow
from apps.api.app.repositories import ClinicalEventRepository
from apps.api.app.settings import get_settings
from apps.api.app.testing import create_schema
from apps.mcp_server.mcp_server.adapters import RepositoryTools
from apps.worker.worker.demo_runtime import handle_event
from apps.worker.worker.investigator import (
    DynamicInvestigator,
    StructuredHTTPInvestigationProvider,
)
from apps.worker.worker.jobs import enqueue_event, run_pending
from apps.worker.worker.providers import DecisionProviderError
from packages.contracts import (
    ActorRef,
    ClinicalEvent,
    EventType,
    LoopState,
    StopReason,
    utcnow,
)
from packages.contracts.investigation import InvestigationAction, InvestigationError
from packages.contracts.runtime import InvestigationScope, ToolObservation
from packages.fixtures.live import demo_events, demo_order_events, seed_live_cases


def _sqlite_engine(tmp_path):
    engine = build_engine(f"sqlite+pysqlite:///{(tmp_path / 'x1.sqlite3').as_posix()}")
    create_schema(engine)
    with session_scope(engine) as session:
        seed_live_cases(session)
    return engine


def _ingest_and_run(engine, events: list[ClinicalEvent]) -> None:
    with session_scope(engine) as session:
        repo = ClinicalEventRepository(session)
        for event in events:
            if not repo.exists(event.event_id):
                repo.add(event)
                enqueue_event(session, event.event_id)
    while run_pending(engine, handle_event):
        pass


def test_investigation_action_contract_validation() -> None:
    call = InvestigationAction(action="CALL_TOOL", tool_name="get_labs", reason="check labs")
    assert call.tool_name == "get_labs"

    finish = InvestigationAction(
        action="FINISH",
        reason="confirmed",
        outcome="CONFIRMED",
        evidence_event_ids=["EVT-1002", "EVT-1003"],
    )
    assert finish.evidence_event_ids == ["EVT-1002", "EVT-1003"]

    with pytest.raises(ValidationError):
        InvestigationAction(action="FINISH", reason="missing ids", outcome="CONFIRMED")

    with pytest.raises(ValidationError):
        InvestigationAction(
            action="FINISH",
            reason="duplicate ids",
            outcome="CONFIRMED",
            evidence_event_ids=["EVT-1002", "EVT-1002"],
        )

    with pytest.raises(ValidationError):
        InvestigationAction(
            action="CALL_TOOL",
            tool_name="delete_all_records",  # type: ignore[arg-type]
            reason="forbidden tool",
        )


def test_dynamic_path_a_unacknowledged_chases_orders_in_three_tools(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Path A (demo step 4): unacknowledged lab triggers get_labs -> get_progress_notes -> get_orders."""
    monkeypatch.setenv("CLINLOOP_INVESTIGATION_MODE", "dynamic")
    get_settings.cache_clear()
    try:
        engine = _sqlite_engine(tmp_path)
        now = utcnow() - timedelta(seconds=5)
        a_note, _b_note, _b_res, _wrong, a_result, _resp, _susc = demo_events(now)
        order_evts = demo_order_events(a_note)

        _ingest_and_run(engine, [a_note, *order_evts, a_result])

        with Session(engine) as session:
            loop = session.scalar(
                select(OpenLoopRow).where(
                    OpenLoopRow.patient_id == "P-1001",
                    OpenLoopRow.encounter_id == "ENC-2001",
                )
            )
            assert loop is not None
            assert loop.state == LoopState.RESULT_AVAILABLE

            run = session.scalar(
                select(AgentRunRow).where(
                    AgentRunRow.loop_id == loop.loop_id,
                    AgentRunRow.trigger_event_id == a_result.event_id,
                )
            )
            assert run is not None
            tool_names = [call["tool_name"] for call in run.tool_calls]
            assert tool_names == [
                "get_scoped_labs",
                "get_scoped_progress_notes",
                "get_scoped_orders",
            ]
            assert run.payload["investigation_mode"] == "dynamic"
            assert run.payload["investigation_outcome"] == "NEEDS_FOLLOWUP"
            observed_evidence = set(run.payload["evidence_event_ids"])
            assert a_result.event_id in observed_evidence
            assert order_evts[0].event_id in observed_evidence
            assert len(run.steps) == 4  # 3 ACT + 1 VERIFY
    finally:
        get_settings.cache_clear()


def test_dynamic_path_b_already_confirmed_stops_early_in_two_tools(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Path B (independent normal confirmed case): stops in 2 tools with no false alarm."""
    monkeypatch.setenv("CLINLOOP_INVESTIGATION_MODE", "dynamic")
    get_settings.cache_clear()
    try:
        engine = _sqlite_engine(tmp_path)
        now = utcnow() - timedelta(seconds=10)
        a_note, _b_note, _b_res, _wrong, a_result, _resp, _susc = demo_events(now)
        order_evts = demo_order_events(a_note)
        # Clinician confirmation already exists in DB before the wait is investigated
        pre_ack = ClinicalEvent(
            event_id="EVT-PRE-ACK-1002",
            patient_id="P-1001",
            encounter_id="ENC-2001",
            event_type=EventType.PROGRESS_NOTE_CREATED,
            event_time=a_result.event_time + timedelta(seconds=1),
            source_time=a_result.event_time + timedelta(seconds=1),
            actor=ActorRef(actor_id="DR-001", role="PHYSICIAN", display_name="Demo Physician"),
            payload_ref="NOTE-PRE-ACK-1002",
            payload={
                "acknowledges_event_id": a_result.event_id,
                "text": "已查看血培养结果并完成临床处置，无需再告警。",
            },
        )
        # Result and clinician acknowledgement arrive before the note creates the wait
        _ingest_and_run(engine, [*order_evts, a_result, pre_ack, a_note])

        with Session(engine) as session:
            loop = session.scalar(
                select(OpenLoopRow).where(
                    OpenLoopRow.patient_id == "P-1001",
                    OpenLoopRow.encounter_id == "ENC-2001",
                )
            )
            assert loop is not None
            assert loop.state == LoopState.ACKNOWLEDGED

            run = session.scalar(
                select(AgentRunRow).where(
                    AgentRunRow.loop_id == loop.loop_id,
                    AgentRunRow.trigger_event_id == a_result.event_id,
                )
            )
            assert run is not None
            tool_names = [call["tool_name"] for call in run.tool_calls]
            assert tool_names == ["get_scoped_labs", "get_scoped_progress_notes"]
            assert run.payload["investigation_outcome"] == "CONFIRMED"
            assert set(run.payload["evidence_event_ids"]) == {
                a_result.event_id,
                pre_ack.event_id,
            }
    finally:
        get_settings.cache_clear()


def test_dynamic_investigator_budget_and_timeout_guards(tmp_path) -> None:
    engine = _sqlite_engine(tmp_path)
    now = utcnow() - timedelta(seconds=5)
    a_note, *_rest = demo_events(now)
    a_result = _rest[3]
    with session_scope(engine) as session:
        repo = ClinicalEventRepository(session)
        repo.add(a_note)
        repo.add(a_result)

    class LoopForeverPolicy:
        name = "loop-policy"

        def decide(self, request):
            return (
                InvestigationAction(
                    action="CALL_TOOL",
                    tool_name="get_labs",
                    reason="keep querying labs",
                ),
                None,
            )

    scope = InvestigationScope(
        patient_id="P-1001",
        encounter_id="ENC-2001",
        item_key="SPEC-3001:BLOOD_CULTURE",
        as_of=utcnow(),
    )
    with Session(engine) as session:
        tools = RepositoryTools(session)
        trace, matched, _notes = DynamicInvestigator(
            tools, provider=LoopForeverPolicy(), max_steps=2
        ).investigate(scope, goal="test budget", trigger_event_id=a_result.event_id)
        assert matched is not None
        assert trace.stop_reason is StopReason.BUDGET_EXCEEDED
        assert trace.budget_used == 2
        assert len(trace.tool_calls) == 2

        ticks = iter([0.0, 0.5, 35.0])
        timeout_trace, _, _ = DynamicInvestigator(
            tools,
            provider=LoopForeverPolicy(),
            max_steps=6,
            timeout_seconds=30.0,
            clock=lambda: next(ticks),
        ).investigate(scope, goal="test timeout", trigger_event_id=a_result.event_id)
        assert timeout_trace.stop_reason is StopReason.BUDGET_EXCEEDED
        assert timeout_trace.error_code == "INVESTIGATION_TIMEOUT"


def test_dynamic_investigator_rejects_fabricated_evidence_and_disallowed_tools(tmp_path) -> None:
    engine = _sqlite_engine(tmp_path)
    now = utcnow() - timedelta(seconds=5)
    a_note, *_rest = demo_events(now)
    a_result = _rest[3]
    with session_scope(engine) as session:
        repo = ClinicalEventRepository(session)
        repo.add(a_note)
        repo.add(a_result)

    class HallucinatingPolicy:
        name = "hallucinate"

        def decide(self, request):
            if not request["called_tools"]:
                return (
                    InvestigationAction(action="CALL_TOOL", tool_name="get_labs", reason="labs"),
                    None,
                )
            return (
                InvestigationAction(
                    action="FINISH",
                    reason="fake id",
                    outcome="CONFIRMED",
                    evidence_event_ids=["EVT-FAKE-9999"],
                ),
                None,
            )

    class MinimalTools:
        def __init__(self, inner):
            self._inner = inner

        def get_scoped_labs(self, scope: InvestigationScope) -> ToolObservation:
            return self._inner.get_scoped_labs(scope)

        def get_scoped_progress_notes(
            self, scope: InvestigationScope, *, result_event_id: str
        ) -> ToolObservation:
            return self._inner.get_scoped_progress_notes(scope, result_event_id=result_event_id)

    class UnavailableToolPolicy:
        name = "unavailable"

        def decide(self, request):
            return (
                InvestigationAction(
                    action="CALL_TOOL", tool_name="get_consults", reason="consults"
                ),
                None,
            )

    scope = InvestigationScope(
        patient_id="P-1001",
        encounter_id="ENC-2001",
        item_key="SPEC-3001:BLOOD_CULTURE",
        as_of=utcnow(),
    )
    with Session(engine) as session:
        tools = RepositoryTools(session)
        with pytest.raises(InvestigationError) as exc_info:
            DynamicInvestigator(tools, provider=HallucinatingPolicy()).investigate(
                scope, goal="verify ids", trigger_event_id=a_result.event_id
            )
        assert exc_info.value.code == "INVESTIGATION_UNOBSERVED_EVIDENCE"

        with pytest.raises(InvestigationError) as exc_tool:
            DynamicInvestigator(MinimalTools(tools), provider=UnavailableToolPolicy()).investigate(
                scope, goal="reject unavailable tool"
            )
        assert exc_tool.value.code == "TOOL_NOT_ALLOWED"


def test_http_investigation_provider_multi_step_and_refusal(tmp_path) -> None:
    engine = _sqlite_engine(tmp_path)
    now = utcnow() - timedelta(seconds=5)
    a_note, *_rest = demo_events(now)
    a_result = _rest[3]
    with session_scope(engine) as session:
        repo = ClinicalEventRepository(session)
        repo.add(a_note)
        repo.add(a_result)

    replies = iter(
        [
            {
                "action": "CALL_TOOL",
                "tool_name": "get_labs",
                "reason": "fetch matching lab",
                "outcome": None,
                "evidence_event_ids": [],
                "summary": None,
            },
            {
                "action": "CALL_TOOL",
                "tool_name": "get_progress_notes",
                "reason": "check clinician ack",
                "outcome": None,
                "evidence_event_ids": [],
                "summary": None,
            },
            {
                "action": "FINISH",
                "tool_name": None,
                "reason": "no ack found",
                "outcome": "NEEDS_FOLLOWUP",
                "evidence_event_ids": [a_result.event_id],
                "summary": "血培养结果待医生确认",
            },
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        content = json.dumps(next(replies), ensure_ascii=False)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 30},
            },
        )

    provider = StructuredHTTPInvestigationProvider(
        "http://127.0.0.1:18532/v1/chat/completions",
        "Qwen2.5-Test",
        "",
        transport=httpx.MockTransport(handler),
    )
    scope = InvestigationScope(
        patient_id="P-1001",
        encounter_id="ENC-2001",
        item_key="SPEC-3001:BLOOD_CULTURE",
        as_of=utcnow(),
    )
    with Session(engine) as session:
        trace, matched, _notes = DynamicInvestigator(
            RepositoryTools(session), provider=provider
        ).investigate(scope, goal="http dynamic test", trigger_event_id=a_result.event_id)
        assert matched is not None
        assert trace.strategy == "http"
        assert trace.outcome == "NEEDS_FOLLOWUP"
        assert trace.evidence_event_ids == [a_result.event_id]
        assert len(trace.model_calls) == 3

    def refusal_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"refusal": "cannot comply"}, "finish_reason": "stop"}]},
        )

    refusing = StructuredHTTPInvestigationProvider(
        "http://127.0.0.1:18532/v1/chat/completions",
        "Qwen2.5-Test",
        "",
        transport=httpx.MockTransport(refusal_handler),
    )
    with pytest.raises(DecisionProviderError) as exc:
        refusing.decide({"available_tools": ["get_labs"], "called_tools": []})
    assert exc.value.code == "MODEL_REFUSAL"
