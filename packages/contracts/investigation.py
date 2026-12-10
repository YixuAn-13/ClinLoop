"""Bounded contracts for dynamic multi-step clinical tool investigation."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, model_validator

from packages.contracts.models import AgentStep, NonEmptyStr, StopReason, StrictModel, ToolCall
from packages.contracts.runtime import RecordID, ToolExecutionError

InvestigationMode = Literal["fixed", "dynamic"]
InvestigationToolName = Literal["get_labs", "get_progress_notes", "get_orders", "get_consults"]
InvestigationOutcome = Literal["CONFIRMED", "NEEDS_FOLLOWUP", "GAP_CANDIDATE"]

ALLOWED_INVESTIGATION_TOOLS: frozenset[str] = frozenset(
    {"get_labs", "get_progress_notes", "get_orders", "get_consults"}
)


class InvestigationError(ToolExecutionError):
    """Safe error code for bounded dynamic investigation failures."""

    _INVESTIGATION_CODES = frozenset(
        {
            "TOOL_NOT_ALLOWED",
            "INVESTIGATION_UNOBSERVED_EVIDENCE",
            "INVESTIGATION_TIMEOUT",
        }
    )

    def __init__(self, code: str) -> None:
        if code in self._INVESTIGATION_CODES:
            self.code = code
            RuntimeError.__init__(self, code)
        else:
            super().__init__(code)


class InvestigationAction(StrictModel):
    """Single bounded decision emitted by a scripted policy or HTTP LLM."""

    action: Literal["CALL_TOOL", "FINISH"]
    tool_name: InvestigationToolName | None = None
    reason: NonEmptyStr
    outcome: InvestigationOutcome | None = None
    evidence_event_ids: list[RecordID] = Field(default_factory=list)
    summary: NonEmptyStr | None = None

    @model_validator(mode="after")
    def _validate_action_shape(self) -> InvestigationAction:
        if self.action == "CALL_TOOL":
            if self.tool_name is None:
                raise ValueError("CALL_TOOL requires a whitelisted tool_name")
            if self.outcome is not None or self.evidence_event_ids:
                raise ValueError("CALL_TOOL cannot specify outcome or evidence_event_ids")
            return self
        if self.tool_name is not None:
            raise ValueError("FINISH cannot specify tool_name")
        if self.outcome is None:
            raise ValueError("FINISH requires an explicit outcome")
        if not self.evidence_event_ids:
            raise ValueError("FINISH requires at least one observed evidence_event_id")
        if len(set(self.evidence_event_ids)) != len(self.evidence_event_ids):
            raise ValueError("FINISH evidence_event_ids must not contain duplicates")
        return self


class InvestigationTrace(StrictModel):
    """Auditable multi-step trace produced by DynamicInvestigator."""

    mode: InvestigationMode
    strategy: Literal["scripted", "http"]
    outcome: InvestigationOutcome | None = None
    evidence_event_ids: list[RecordID] = Field(default_factory=list)
    summary: str | None = None
    steps: list[AgentStep] = Field(default_factory=list)
    tool_calls: list[ToolCall] = Field(default_factory=list)
    stop_reason: StopReason
    model_calls: list[dict[str, Any]] = Field(default_factory=list)
    budget_used: int = Field(default=0, ge=0)
    error_code: str | None = None
