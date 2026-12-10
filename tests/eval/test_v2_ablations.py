"""Tests for V2.0 X2 fair multi-option eval, ablations, and web summary exporter."""

from __future__ import annotations

import pytest

from apps.api.app.db import build_engine, session_scope
from apps.api.app.db_models import Encounter
from apps.api.app.repositories import PatientRepository
from apps.api.app.testing import create_schema
from eval.baselines.durable import DurableClinLoopAdapter
from eval.baselines.providers import HTTPModelProvider
from eval.config import ExperimentConfig
from eval.export_web_summary import select_stratified_16
from eval.generators.cases import generate_cases
from eval.metrics.report import run_all_methods
from packages.contracts import ActorRef, ClinicalEvent, EventType, utcnow


def test_http_model_provider_allows_loopback_without_api_key_but_requires_key_for_https() -> None:
    local = HTTPModelProvider(
        endpoint="http://127.0.0.1:18532/v1/chat/completions",
        model="Qwen2.5-Test",
        api_key="",
    )
    assert local.name == "Qwen2.5-Test"

    with pytest.raises(ValueError):
        HTTPModelProvider(
            endpoint="https://api.example.com/v1/chat/completions",
            model="Qwen2.5-Test",
            api_key="",
        )


def test_register_model_options_provides_four_deterministic_options_with_three_distractors(
    tmp_path,
) -> None:
    engine = build_engine(f"sqlite+pysqlite:///{(tmp_path / 'opts.sqlite3').as_posix()}")
    create_schema(engine)
    with session_scope(engine) as session:
        PatientRepository(session).ensure(
            patient_id="SYN-P-1", encounter_id="SYN-ENC-1", display_name="SYN-P-1"
        )
        now = utcnow()
        event = ClinicalEvent(
            event_id="SYN-EVT-1",
            patient_id="SYN-P-1",
            encounter_id="SYN-ENC-1",
            event_type=EventType.NOTE_CREATED,
            event_time=now,
            source_time=now,
            actor=ActorRef(actor_id="DR-1", role="PHYSICIAN"),
            payload_ref="NOTE-1",
            payload={"item_key": "SYN-WORK-1", "text": "Follow up blood culture."},
        )
        DurableClinLoopAdapter._register_model_options(session, event)
        options = event.payload["followup_options"]
        assert len(options) == 4
        keys = [opt["item_key"] for opt in options]
        assert "SYN-WORK-1" in keys
        assert len(set(keys)) == 4
        encounter = session.get(Encounter, "SYN-ENC-1")
        assert encounter is not None
        assert encounter.payload["followup_options"] == options


def test_no_memory_ablation_and_dynamic_tool_policy_on_synthetic_cases() -> None:
    cases = generate_cases(8, 20260928)
    fixed_cfg = ExperimentConfig(
        agent_provider="scripted", trigger_mode="event", tool_policy="fixed"
    )
    dynamic_cfg = ExperimentConfig(
        agent_provider="scripted", trigger_mode="event", tool_policy="dynamic"
    )
    no_mem_cfg = ExperimentConfig(
        agent_provider="scripted", trigger_mode="event", memory_enabled=False
    )

    rep_fixed = run_all_methods(
        cases,
        runtime_factory=lambda: DurableClinLoopAdapter(fixed_cfg),
        experiment=fixed_cfg,
    )
    rep_dynamic = run_all_methods(
        cases,
        runtime_factory=lambda: DurableClinLoopAdapter(dynamic_cfg),
        experiment=dynamic_cfg,
    )
    rep_no_mem = run_all_methods(
        cases,
        runtime_factory=lambda: DurableClinLoopAdapter(no_mem_cfg),
        experiment=no_mem_cfg,
    )

    assert rep_fixed.methods["ClinLoop"].metrics.gap_recall == 1.0
    assert rep_dynamic.methods["ClinLoop"].metrics.gap_recall == 1.0
    # Dynamic investigator chases orders on unacknowledged results, producing >= fixed tool calls.
    assert rep_dynamic.methods["ClinLoop"].tool_calls > rep_fixed.methods["ClinLoop"].tool_calls
    # Removing cross-event memory causes cross-stage gaps and handoff continuity to fail.
    assert rep_no_mem.methods["ClinLoop"].metrics.gap_recall == 0.0
    assert rep_no_mem.methods["ClinLoop"].metrics.handoff_omission_rate == 1.0


def test_select_stratified_16_produces_balanced_subset() -> None:
    cases = generate_cases(100, 20260928)
    subset = select_stratified_16(cases)
    assert len(subset) == 16
    counts: dict[str, int] = {}
    for case in subset:
        label = case.annotation.defect_type.value if case.annotation.defect_type else "normal"
        counts[label] = counts.get(label, 0) + 1
    assert counts == {
        "normal": 4,
        "PLAN_WITHOUT_ORDER": 3,
        "ORDER_WITHOUT_EXECUTION": 3,
        "RESULT_WITHOUT_ACKNOWLEDGEMENT": 3,
        "LOOP_MISSING_FROM_HANDOFF": 3,
    }
