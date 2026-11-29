"""Shared contracts for scoped clinical investigation and follow-up."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BeforeValidator, ConfigDict, Field, model_validator

from packages.contracts.models import AwareDatetime, ClinicalEvent, NonEmptyStr, StrictModel

ItemKey = Annotated[NonEmptyStr, Field(max_length=128)]
RecordID = Annotated[NonEmptyStr, Field(max_length=64)]
DecisionMode = Literal["scripted", "http"]


def _require_canonical_identifier(value: object) -> object:
    if isinstance(value, str) and value != value.strip():
        raise ValueError("follow-up identifier must match its registered form")
    return value


ModelItemKey = Annotated[ItemKey, BeforeValidator(_require_canonical_identifier)]


class InvestigationScope(StrictModel):
    model_config = ConfigDict(frozen=True)

    patient_id: RecordID
    encounter_id: RecordID
    item_key: ItemKey
    as_of: AwareDatetime


class ToolObservation(StrictModel):
    tool_name: NonEmptyStr
    scope: InvestigationScope
    records: list[ClinicalEvent] = Field(default_factory=list)
    searched_sources: list[NonEmptyStr] = Field(default_factory=list)
    ok: bool
    error_code: NonEmptyStr | None = None

    @model_validator(mode="after")
    def _validate_status(self) -> ToolObservation:
        if self.ok and self.error_code is not None:
            raise ValueError("a successful tool observation cannot have an error code")
        if not self.ok and (self.error_code is None or self.records):
            raise ValueError("a failed tool observation requires an error code and no records")
        return self


class FollowupIntentCandidate(StrictModel):
    item_key: ItemKey
    goal: NonEmptyStr


class ModelFollowupOption(StrictModel):
    item_key: ModelItemKey
    label: Annotated[NonEmptyStr, Field(max_length=240)]


class ModelIntentRequest(StrictModel):
    note_text: Annotated[NonEmptyStr, Field(max_length=4000)]
    followup_options: list[ModelFollowupOption] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def _unique_keys(self) -> ModelIntentRequest:
        if len({option.item_key for option in self.followup_options}) != len(self.followup_options):
            raise ValueError("duplicate follow-up option")
        return self

    @classmethod
    def bind(cls, payload: dict[str, Any], registered_options: object) -> ModelIntentRequest:
        if "item_key" in payload or "goal" in payload:
            raise ValueError("HTTP decision notes require registered options and source text")
        if not isinstance(registered_options, list):
            raise ValueError("encounter has no registered follow-up options")
        request = cls(
            note_text=payload.get("text"), followup_options=payload.get("followup_options")
        )
        registry = [ModelFollowupOption.model_validate(option) for option in registered_options]
        by_key = {option.item_key: option.label for option in registry}
        if len(by_key) != len(registry) or any(
            by_key.get(option.item_key) != option.label for option in request.followup_options
        ):
            raise ValueError("follow-up options must match this synthetic encounter's registration")
        return request


class ModelIntentSelection(StrictModel):
    item_key: ModelItemKey | None


class ModelIntentDecision(ModelIntentSelection):
    duration_ms: int = Field(ge=0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)


class ResultAcknowledgement(StrictModel):
    acknowledges_event_id: RecordID
    loop_id: RecordID | None = None
    next_item_key: ItemKey | None = None
    next_goal: NonEmptyStr | None = None


def is_susceptibility_followup(item_key: str, next_item_key: str) -> bool:
    specimen, separator, stage = item_key.rpartition(":")
    return bool(
        separator
        and specimen
        and stage == "BLOOD_CULTURE"
        and next_item_key == f"{specimen}:SUSCEPTIBILITY"
    )


class ToolExecutionError(RuntimeError):
    """Safe error for a failed demo tool or ambiguous matching operation."""

    _CODES = frozenset(
        {
            "UNKNOWN_SCOPE",
            "RESULT_NOT_VISIBLE",
            "QUERY_FAILED",
            "TOOL_QUERY_FAILED",
            "AMBIGUOUS_RESULT",
            "AMBIGUOUS_ACKNOWLEDGEMENT",
            "ACKNOWLEDGEMENT_STALE",
            "ACKNOWLEDGEMENT_BLOCKED",
            "INVALID_FOLLOWUP",
            "MCP_ENDPOINT_INVALID",
            "MCP_UNAVAILABLE",
            "MCP_INVALID_RESPONSE",
            "MCP_SCOPE_MISMATCH",
            "MCP_SOURCE_MISMATCH",
        }
    )

    def __init__(self, code: str) -> None:
        self.code = code if code in self._CODES else "TOOL_QUERY_FAILED"
        super().__init__(self.code)
