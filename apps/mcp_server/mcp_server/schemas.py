from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from packages.contracts import ClinicalEvent
from packages.contracts.models import AwareDatetime, StrictModel
from packages.contracts.runtime import ItemKey, RecordID

ReadHours = Annotated[int, Field(ge=1, le=720, strict=True)]
ReadError = Literal["UNKNOWN_SCOPE", "RESULT_NOT_VISIBLE", "QUERY_FAILED", "INVALID_TOOL_ARGUMENTS"]


class MCPReadScope(StrictModel):
    patient_id: RecordID
    encounter_id: RecordID
    as_of: AwareDatetime
    item_key: ItemKey | None = None


class MCPReadResult(StrictModel):
    tool_name: str
    scope: MCPReadScope
    records: list[ClinicalEvent] = Field(default_factory=list)
    searched_sources: list[str] = Field(default_factory=list)
    ok: bool
    error_code: ReadError | None = None


class ToolRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    patient_id: str | None = None
    loop_id: str | None = None
    finding_id: str | None = None
    payload: dict[str, Any] = {}
