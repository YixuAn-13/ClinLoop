"""Lightweight bounded dynamic multi-step tool investigator (V2.0 X1).

Runs a controlled OBSERVE -> DECIDE -> ACT -> VERIFY loop over read-only
scoped clinical tools. Models and policies can only choose whitelisted read
tools or submit an evidence-bound FINISH conclusion; all state mutations remain
owned by Deterministic Guard and clinician review.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from collections.abc import Callable
from hashlib import sha256
from time import monotonic
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx

from apps.mcp_server.mcp_server.schemas import MCPReadScope
from apps.worker.worker.providers import DecisionProviderError
from packages.contracts import (
    AgentStep,
    AgentStepKind,
    ClinicalEvent,
    EventType,
    StopReason,
    ToolCall,
    utcnow,
)
from packages.contracts.investigation import (
    ALLOWED_INVESTIGATION_TOOLS,
    InvestigationAction,
    InvestigationError,
    InvestigationTrace,
)
from packages.contracts.runtime import InvestigationScope, ToolExecutionError, ToolObservation

_MAX_RESPONSE_BYTES = 65_536
_CLINICIAN_ROLES = frozenset({"PHYSICIAN", "CLINICIAN"})
_INVESTIGATION_SYSTEM_PROMPT = (
    "You are a bounded clinical workflow continuity investigator working on synthetic records. "
    "Decide either CALL_TOOL (using only the listed unread read-only tools) or FINISH with an "
    "outcome and evidence_event_ids strictly copied from observed records. "
    "Do not diagnose, recommend treatment, alter orders, or fabricate any event ID. "
    "If clinician acknowledgement for the result is already observed, finish immediately as "
    "CONFIRMED. If unacknowledged, inspect orders when available before finishing as "
    "NEEDS_FOLLOWUP. Return only the requested JSON object."
)


class InvestigationContext(Protocol):
    """Minimal read-only tool gateway consumed by DynamicInvestigator."""

    def get_scoped_labs(self, scope: InvestigationScope) -> ToolObservation: ...

    def get_scoped_progress_notes(
        self, scope: InvestigationScope, *, result_event_id: str
    ) -> ToolObservation: ...


class InvestigationDecisionProvider(Protocol):
    name: str

    def decide(
        self, request: dict[str, Any]
    ) -> tuple[InvestigationAction, dict[str, Any] | None]: ...


def _step_key(seed: str, index: int, tag: str) -> str:
    digest = sha256(f"{seed}\x00{index}\x00{tag}".encode()).hexdigest()[:32]
    return f"STEP-{digest}"


def _is_valid_clinician_ack(
    note: ClinicalEvent,
    *,
    result: ClinicalEvent,
    owner: str | None,
    loop_id: str | None,
) -> bool:
    if (
        note.event_type is not EventType.PROGRESS_NOTE_CREATED
        or note.actor.role not in _CLINICIAN_ROLES
        or note.event_time < result.event_time
        or note.payload.get("acknowledges_event_id") != result.event_id
    ):
        return False
    if owner is not None and note.actor.actor_id != owner:
        return False
    note_loop = note.payload.get("loop_id")
    return not (loop_id is not None and note_loop is not None and note_loop != loop_id)


class ScriptedInvestigationPolicy:
    """Deterministic observation-driven multi-step policy for reproducible runs.

    Demonstrates two distinct bounded tool paths based on real tool output:
    - Confirmed result: get_labs -> get_progress_notes -> FINISH(CONFIRMED) in 2 steps.
    - Unacknowledged result: get_labs -> get_progress_notes -> get_orders -> FINISH(NEEDS_FOLLOWUP) in 3 steps.
    """

    name = "scripted-dynamic-policy"

    def decide(self, request: dict[str, Any]) -> tuple[InvestigationAction, dict[str, Any] | None]:
        called: list[str] = request["called_tools"]
        available: list[str] = request["available_tools"]
        summary: dict[str, Any] = request["observations"]

        if "get_labs" not in called:
            return (
                InvestigationAction(
                    action="CALL_TOOL",
                    tool_name="get_labs",
                    reason="核对作用域内的匹配检验结果记录",
                ),
                None,
            )

        lab_ids: list[str] = summary.get("lab_event_ids", [])
        if "get_progress_notes" not in called:
            return (
                InvestigationAction(
                    action="CALL_TOOL",
                    tool_name="get_progress_notes",
                    reason="检查该检验结果是否已有对应医生的病程确认记录",
                ),
                None,
            )

        ack_ids: list[str] = summary.get("valid_ack_event_ids", [])
        if ack_ids:
            evidence_ids = list(dict.fromkeys([*lab_ids[:1], ack_ids[0]]))
            return (
                InvestigationAction(
                    action="FINISH",
                    reason="已观察到医生对本次结果的明确确认记录，提前终止调查",
                    outcome="CONFIRMED",
                    evidence_event_ids=evidence_ids,
                    summary="已核实检验结果及同次就诊医生确认记录，提前结束调查，不触发续办告警。",
                ),
                None,
            )

        if "get_orders" not in called and "get_orders" in available:
            return (
                InvestigationAction(
                    action="CALL_TOOL",
                    tool_name="get_orders",
                    reason="未发现医生确认记录，继续追查医嘱与标本采集执行链以补齐上下文",
                ),
                None,
            )

        order_ids: list[str] = summary.get("order_event_ids", [])
        evidence_ids = list(dict.fromkeys([*lab_ids[:1], *order_ids[:2]]))
        return (
            InvestigationAction(
                action="FINISH",
                reason="未查见医生确认记录，已核对医嘱与执行来源，提交待医生继续事项",
                outcome="NEEDS_FOLLOWUP",
                evidence_event_ids=evidence_ids,
                summary="结果已到达且未见医生确认，已通过多步只读工具核对医嘱与采集链，待医生确认。",
            ),
            None,
        )


class StructuredHTTPInvestigationProvider:
    """Opt-in OpenAI-compatible HTTP provider for bounded dynamic tool decisions."""

    def __init__(
        self,
        endpoint: str,
        model: str,
        api_key: str,
        *,
        timeout_seconds: float = 20,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        try:
            url = urlsplit(endpoint)
            port = url.port
        except ValueError:
            raise DecisionProviderError("MODEL_CONFIG_INVALID") from None
        is_loopback = url.hostname in {"localhost", "127.0.0.1", "::1"}
        if (
            not url.hostname
            or not url.path
            or port == 0
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or not (url.scheme == "https" or (url.scheme == "http" and is_loopback))
            or (not is_loopback and not api_key.strip())
            or not api_key.isascii()
            or any(ord(ch) < 33 for ch in api_key)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,199}", model)
            or (api_key and api_key in model)
            or not math.isfinite(timeout_seconds)
            or not 0 < timeout_seconds <= 60
        ):
            raise DecisionProviderError("MODEL_CONFIG_INVALID")
        self.name = model
        self.timeout_seconds = timeout_seconds
        self._endpoint = endpoint
        self._api_key = api_key
        self._transport = transport

    def decide(self, request: dict[str, Any]) -> tuple[InvestigationAction, dict[str, Any] | None]:
        return asyncio.run(self.decide_async(request))

    async def decide_async(
        self, request: dict[str, Any]
    ) -> tuple[InvestigationAction, dict[str, Any]]:
        remaining_tools = [
            tool for tool in request["available_tools"] if tool not in request["called_tools"]
        ]
        tool_enum = remaining_tools or list(request["available_tools"])
        schema = {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["CALL_TOOL", "FINISH"]},
                "tool_name": {"anyOf": [{"type": "string", "enum": tool_enum}, {"type": "null"}]},
                "reason": {"type": "string", "minLength": 1, "maxLength": 400},
                "outcome": {
                    "anyOf": [
                        {
                            "type": "string",
                            "enum": ["CONFIRMED", "NEEDS_FOLLOWUP", "GAP_CANDIDATE"],
                        },
                        {"type": "null"},
                    ]
                },
                "evidence_event_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "summary": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            },
            "required": [
                "action",
                "tool_name",
                "reason",
                "outcome",
                "evidence_event_ids",
                "summary",
            ],
            "additionalProperties": False,
        }
        body = {
            "model": self.name,
            "messages": [
                {"role": "system", "content": _INVESTIGATION_SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(request, ensure_ascii=False)},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "investigation_action",
                    "strict": True,
                    "schema": schema,
                },
            },
            "stream": False,
            "max_completion_tokens": 300,
        }
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        started = monotonic()
        try:
            async with asyncio.timeout(self.timeout_seconds):
                async with httpx.AsyncClient(
                    timeout=self.timeout_seconds,
                    transport=self._transport,
                    follow_redirects=False,
                    trust_env=False,
                ) as client:
                    async with client.stream(
                        "POST", self._endpoint, json=body, headers=headers
                    ) as response:
                        if not response.is_success:
                            raise DecisionProviderError("MODEL_HTTP_ERROR")
                        data = bytearray()
                        async for chunk in response.aiter_bytes():
                            if len(data) + len(chunk) > _MAX_RESPONSE_BYTES:
                                raise DecisionProviderError("MODEL_RESPONSE_TOO_LARGE")
                            data.extend(chunk)
        except (TimeoutError, httpx.TimeoutException):
            raise DecisionProviderError("MODEL_TIMEOUT") from None
        except httpx.HTTPError:
            raise DecisionProviderError("MODEL_TRANSPORT_ERROR") from None

        try:
            payload = json.loads(data)
            choices = payload["choices"]
            if len(choices) != 1:
                raise DecisionProviderError("MODEL_INCOMPLETE_RESPONSE")
            choice = choices[0]
            message = choice["message"]
            if message.get("refusal"):
                raise DecisionProviderError("MODEL_REFUSAL")
            if choice.get("finish_reason") not in {None, "stop"}:
                raise DecisionProviderError("MODEL_INCOMPLETE_RESPONSE")
            if message.get("tool_calls") or message.get("function_call"):
                raise DecisionProviderError("MODEL_SCHEMA_INVALID")
            action = InvestigationAction.model_validate_json(message["content"], strict=True)
        except DecisionProviderError:
            raise
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            raise DecisionProviderError("MODEL_SCHEMA_INVALID") from None

        usage = payload.get("usage")
        meta = {
            "model_name": self.name,
            "duration_ms": round((monotonic() - started) * 1000),
            "input_tokens": _token_count(usage, "prompt_tokens"),
            "output_tokens": _token_count(usage, "completion_tokens"),
        }
        return action, meta


def _token_count(usage: object, name: str) -> int | None:
    count = usage.get(name) if isinstance(usage, dict) else None
    return count if type(count) is int and 0 <= count <= 1_000_000 else None


class DynamicInvestigator:
    """Bounded multi-step investigator over scoped read-only clinical tools."""

    def __init__(
        self,
        tools: Any,
        *,
        provider: InvestigationDecisionProvider | None = None,
        strategy: str | None = None,
        max_steps: int = 6,
        timeout_seconds: float = 30.0,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if max_steps < 1 or max_steps > 12:
            raise ValueError("max_steps must be between 1 and 12")
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive and finite")
        self.tools = tools
        self.provider: InvestigationDecisionProvider = provider or ScriptedInvestigationPolicy()
        self.strategy = strategy or (
            "http" if isinstance(self.provider, StructuredHTTPInvestigationProvider) else "scripted"
        )
        self.max_steps = max_steps
        self.timeout_seconds = timeout_seconds
        self.clock = clock

    def available_tools(self) -> list[str]:
        names = ["get_labs", "get_progress_notes"]
        if hasattr(self.tools, "get_scoped_orders") or hasattr(self.tools, "read_scoped"):
            names.append("get_orders")
        if hasattr(self.tools, "get_scoped_consults") or hasattr(self.tools, "read_scoped"):
            names.append("get_consults")
        return names

    def investigate(
        self,
        scope: InvestigationScope,
        *,
        goal: str,
        trigger_event_id: str | None = None,
        owner: str | None = None,
        loop_id: str | None = None,
    ) -> tuple[InvestigationTrace, ClinicalEvent | None, list[ClinicalEvent]]:
        """Execute bounded multi-step investigation.

        Returns ``(trace, matched_lab_result, observed_progress_notes)``.
        Raises ``ToolExecutionError`` on tool query failure, ambiguous results,
        unwhitelisted tools, or fabricated evidence IDs.
        """
        started = self.clock()
        available = self.available_tools()
        called_tools: list[str] = []
        observed_ids: set[str] = set()
        observations_summary: dict[str, Any] = {
            "lab_event_ids": [],
            "progress_note_event_ids": [],
            "valid_ack_event_ids": [],
            "order_event_ids": [],
            "consult_event_ids": [],
        }
        steps: list[AgentStep] = []
        tool_calls: list[ToolCall] = []
        model_calls: list[dict[str, Any]] = []
        matched_result: ClinicalEvent | None = None
        observed_notes: list[ClinicalEvent] = []
        seed = f"{loop_id or scope.patient_id}:{scope.item_key}:{trigger_event_id or ''}"

        for step_index in range(1, self.max_steps + 1):
            if self.clock() - started > self.timeout_seconds:
                return (
                    InvestigationTrace(
                        mode="dynamic",
                        strategy=self.strategy,  # type: ignore[arg-type]
                        steps=steps,
                        tool_calls=tool_calls,
                        stop_reason=StopReason.BUDGET_EXCEEDED,
                        model_calls=model_calls,
                        budget_used=step_index - 1,
                        error_code="INVESTIGATION_TIMEOUT",
                    ),
                    matched_result,
                    observed_notes,
                )

            decision_request = {
                "goal": goal,
                "scope": scope.model_dump(mode="json"),
                "trigger_event_id": trigger_event_id,
                "available_tools": available,
                "called_tools": list(called_tools),
                "step_index": step_index,
                "max_steps": self.max_steps,
                "observations": observations_summary,
            }
            action, model_meta = self.provider.decide(decision_request)
            if model_meta is not None:
                model_calls.append(model_meta)

            if self.clock() - started > self.timeout_seconds:
                return (
                    InvestigationTrace(
                        mode="dynamic",
                        strategy=self.strategy,  # type: ignore[arg-type]
                        steps=steps,
                        tool_calls=tool_calls,
                        stop_reason=StopReason.BUDGET_EXCEEDED,
                        model_calls=model_calls,
                        budget_used=step_index,
                        error_code="INVESTIGATION_TIMEOUT",
                    ),
                    matched_result,
                    observed_notes,
                )

            if action.action == "FINISH":
                invalid = [eid for eid in action.evidence_event_ids if eid not in observed_ids]
                if invalid:
                    raise InvestigationError("INVESTIGATION_UNOBSERVED_EVIDENCE")
                now = utcnow()
                steps.append(
                    AgentStep(
                        step_id=_step_key(seed, step_index, "VERIFY"),
                        kind=AgentStepKind.VERIFY,
                        reason=action.reason,
                        input_ref=trigger_event_id
                        or (matched_result.event_id if matched_result else None),
                        output_ref=action.evidence_event_ids[0],
                        started_at=now,
                        finished_at=now,
                    )
                )
                stop = (
                    StopReason.REQUIRES_CLINICIAN_REVIEW
                    if action.outcome == "GAP_CANDIDATE"
                    else StopReason.SUFFICIENT_EVIDENCE
                )
                return (
                    InvestigationTrace(
                        mode="dynamic",
                        strategy=self.strategy,  # type: ignore[arg-type]
                        outcome=action.outcome,
                        evidence_event_ids=action.evidence_event_ids,
                        summary=action.summary or action.reason,
                        steps=steps,
                        tool_calls=tool_calls,
                        stop_reason=stop,
                        model_calls=model_calls,
                        budget_used=step_index,
                    ),
                    matched_result,
                    observed_notes,
                )

            # CALL_TOOL path
            tool_name = action.tool_name
            if tool_name not in ALLOWED_INVESTIGATION_TOOLS or tool_name not in available:
                raise InvestigationError("TOOL_NOT_ALLOWED")

            now = utcnow()
            observation = self._invoke_tool(
                tool_name,
                scope,
                result_event_id=matched_result.event_id if matched_result else trigger_event_id,
            )
            if not observation.ok:
                raise ToolExecutionError(observation.error_code or "TOOL_QUERY_FAILED")

            called_tools.append(tool_name)
            records = observation.records
            for record in records:
                observed_ids.add(record.event_id)

            target_id: str | None = None
            result_ref: str | None = records[0].event_id if records else None

            if tool_name == "get_labs":
                matching = [
                    rec
                    for rec in records
                    if trigger_event_id is None or rec.event_id == trigger_event_id
                ]
                if trigger_event_id is None and len(matching) > 1:
                    raise ToolExecutionError("AMBIGUOUS_RESULT")
                matched_result = matching[0] if matching else None
                observations_summary["lab_event_ids"] = [rec.event_id for rec in matching]
                if matched_result is None:
                    # Record observation and stop early if no result is visible yet.
                    call = self._build_tool_call(observation, result_id=None)
                    tool_calls.append(call)
                    steps.append(
                        AgentStep(
                            step_id=_step_key(seed, step_index, tool_name),
                            kind=AgentStepKind.ACT,
                            tool_call=call,
                            reason=action.reason,
                            input_ref=trigger_event_id,
                            output_ref=None,
                            started_at=now,
                            finished_at=utcnow(),
                        )
                    )
                    if trigger_event_id is not None:
                        raise RuntimeError("TRIGGER_RESULT_NOT_VISIBLE")
                    return (
                        InvestigationTrace(
                            mode="dynamic",
                            strategy=self.strategy,  # type: ignore[arg-type]
                            steps=steps,
                            tool_calls=tool_calls,
                            stop_reason=StopReason.WAITING_EXTERNAL_EVENT,
                            model_calls=model_calls,
                            budget_used=step_index,
                        ),
                        None,
                        [],
                    )
                result_ref = matched_result.event_id
            elif tool_name == "get_progress_notes":
                target_id = matched_result.event_id if matched_result else trigger_event_id
                observed_notes = list(records)
                observations_summary["progress_note_event_ids"] = [r.event_id for r in records]
                if matched_result is not None:
                    observations_summary["valid_ack_event_ids"] = [
                        r.event_id
                        for r in records
                        if _is_valid_clinician_ack(
                            r, result=matched_result, owner=owner, loop_id=loop_id
                        )
                    ]
            elif tool_name == "get_orders":
                observations_summary["order_event_ids"] = [r.event_id for r in records]
            elif tool_name == "get_consults":
                observations_summary["consult_event_ids"] = [r.event_id for r in records]

            call = self._build_tool_call(observation, target_id=target_id, result_id=result_ref)
            tool_calls.append(call)
            steps.append(
                AgentStep(
                    step_id=_step_key(seed, step_index, tool_name),
                    kind=AgentStepKind.ACT,
                    tool_call=call,
                    reason=action.reason,
                    input_ref=trigger_event_id
                    or (matched_result.event_id if matched_result else None),
                    output_ref=call.result_ref,
                    started_at=now,
                    finished_at=utcnow(),
                )
            )

        return (
            InvestigationTrace(
                mode="dynamic",
                strategy=self.strategy,  # type: ignore[arg-type]
                steps=steps,
                tool_calls=tool_calls,
                stop_reason=StopReason.BUDGET_EXCEEDED,
                model_calls=model_calls,
                budget_used=self.max_steps,
            ),
            matched_result,
            observed_notes,
        )

    def _invoke_tool(
        self,
        tool_name: str,
        scope: InvestigationScope,
        *,
        result_event_id: str | None = None,
    ) -> ToolObservation:
        if tool_name == "get_labs":
            return self.tools.get_scoped_labs(scope)
        if tool_name == "get_progress_notes":
            if not result_event_id:
                return ToolObservation(
                    tool_name="get_scoped_progress_notes",
                    scope=scope,
                    ok=False,
                    error_code="RESULT_NOT_VISIBLE",
                )
            return self.tools.get_scoped_progress_notes(scope, result_event_id=result_event_id)
        if tool_name == "get_orders":
            if hasattr(self.tools, "get_scoped_orders"):
                return self.tools.get_scoped_orders(scope)
            return self._fallback_read_scoped("get_orders", scope)
        if tool_name == "get_consults":
            if hasattr(self.tools, "get_scoped_consults"):
                return self.tools.get_scoped_consults(scope)
            return self._fallback_read_scoped("get_consults", scope)
        raise InvestigationError("TOOL_NOT_ALLOWED")

    def _fallback_read_scoped(self, name: str, scope: InvestigationScope) -> ToolObservation:
        mcp_scope = MCPReadScope(
            patient_id=scope.patient_id,
            encounter_id=scope.encounter_id,
            item_key=scope.item_key,
            as_of=scope.as_of,
        )
        result = self.tools.read_scoped(name, mcp_scope)
        return ToolObservation(
            tool_name=f"get_scoped_{name.removeprefix('get_')}",
            scope=scope,
            records=result.records,
            searched_sources=result.searched_sources,
            ok=result.ok,
            error_code=result.error_code,
        )

    @staticmethod
    def _build_tool_call(
        observation: ToolObservation,
        *,
        target_id: str | None = None,
        result_id: str | None = None,
    ) -> ToolCall:
        arguments = observation.scope.model_dump(mode="json")
        if target_id is not None:
            arguments["result_event_id"] = target_id
        return ToolCall(
            tool_name=observation.tool_name,
            arguments=arguments,
            result_ref=result_id
            or (observation.records[0].event_id if observation.records else None),
            ok=observation.ok,
            error_code=observation.error_code,
        )
