"""Experiment switches supported by the durable evaluation runtime."""

from typing import Literal

from packages.contracts.investigation import InvestigationMode
from packages.contracts.models import StrictModel


class ExperimentConfig(StrictModel):
    agent_provider: Literal["scripted", "http"] = "scripted"
    trigger_mode: Literal["event", "handoff"] = "event"
    memory_enabled: bool = True
    tool_policy: InvestigationMode = "fixed"
