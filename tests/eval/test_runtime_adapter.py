from datetime import timedelta

from eval.generators.cases import generate_cases
from eval.metrics.definitions import compute_metrics
from eval.replay.replayer import canonicalize, replay
from packages.contracts import EventType


def test_durable_runtime_projects_persisted_findings_and_drafts():
    from eval.baselines.durable import DurableClinLoopAdapter

    cases = generate_cases(8, 42)
    results = [replay(case, DurableClinLoopAdapter()) for case in cases]

    for case, result in zip(cases, results, strict=True):
        assert all(job["status"] == "DONE" for job in result.final_states["jobs"])
        assert len(result.final_states["loops"]) == 1
        assert result.final_states["drafts"][0]["status"] == "DRAFT"
        assert result.prediction.handoff.item_ids == case.annotation.eligible_handoff_items
        assert result.tool_calls
        assert any(run.resumed_from_run_id for run in result.runs)
    metrics = compute_metrics(cases, results)
    assert metrics.true_positives == metrics.gaps
    assert metrics.false_alarms == 0
    assert metrics.finding_evidence_coverage == metrics.handoff_evidence_coverage == 1


def test_durable_replay_ignores_gold_and_restarts_with_an_empty_case_database():
    from eval.baselines.durable import DurableClinLoopAdapter

    case = generate_cases(1, 42)[0]
    blinded = case.model_copy(deep=True)
    blinded.annotation.eligible_handoff_items = ["GOLD-MARKER"]
    blinded.evidence = []
    first = replay(case, DurableClinLoopAdapter())
    second = replay(blinded, DurableClinLoopAdapter())
    assert first.prediction == second.prediction
    assert canonicalize(first.final_states) == canonicalize(second.final_states)
    assert [call.tool_name for call in first.tool_calls] == [
        call.tool_name for call in second.tool_calls
    ]
    assert set(second.final_states["recorded_event_ids"]) == {
        event.event_id for event in case.events
    }


def test_durable_runtime_does_not_acknowledge_ambiguous_same_item_labs():
    from eval.baselines.durable import DurableClinLoopAdapter

    case = generate_cases(1, 42)[0]
    lab = next(event for event in case.events if event.event_type is EventType.LAB_RESULT_CREATED)
    case.events.append(lab.model_copy(update={"event_id": "ANOTHER-LAB", "payload_ref": "RAW-LAB"}))
    result = replay(case, DurableClinLoopAdapter())
    assert len(result.prediction.findings) == 1
    assert result.prediction.findings[0].finding_type == "RESULT_WITHOUT_ACKNOWLEDGEMENT"


def test_handoff_only_defers_processing_without_removing_records():
    from eval.baselines.durable import DurableClinLoopAdapter
    from eval.config import ExperimentConfig

    case = generate_cases(1, 42)[0]
    case.events = [
        event for event in case.events if event.event_type is not EventType.HANDOFF_STARTED
    ]
    regular = replay(case, DurableClinLoopAdapter())
    deferred = replay(case, DurableClinLoopAdapter(ExperimentConfig(trigger_mode="handoff")))
    assert regular.runs and not deferred.runs
    assert regular.final_states["recorded_event_ids"] == deferred.final_states["recorded_event_ids"]
    assert all(job["status"] == "PENDING" for job in deferred.final_states["jobs"])


def test_late_recorded_response_cannot_erase_gap_observed_at_handoff():
    from eval.baselines.durable import DurableClinLoopAdapter

    case = generate_cases(1, 42)[0]
    handoff = next(event for event in case.events if event.event_type is EventType.HANDOFF_STARTED)
    response = next(
        event for event in case.events if event.event_type is EventType.PROGRESS_NOTE_CREATED
    )
    response.source_time = handoff.event_time + timedelta(minutes=1)

    result = replay(case, DurableClinLoopAdapter())
    assert result.prediction.findings[0].finding_type == "RESULT_WITHOUT_ACKNOWLEDGEMENT"
    assert result.prediction.findings[0].detected_at == handoff.event_time
    assert result.final_states["loops"][0]["state"] == "ACKNOWLEDGED"


def test_failed_worker_provider_call_is_kept_in_the_eval_result():
    from apps.worker.worker.providers import DecisionProviderError
    from eval.baselines.durable import DurableClinLoopAdapter
    from eval.config import ExperimentConfig

    class BrokenProvider:
        name = "offline-test-provider"
        timeout_seconds = 1.0

        async def decide(self, request):
            assert len(request.followup_options) == 1
            assert set(request.model_dump()) == {"note_text", "followup_options"}
            raise DecisionProviderError("MODEL_TIMEOUT")

    case = generate_cases(1, 42)[0]
    outcome = replay(
        case,
        DurableClinLoopAdapter(
            ExperimentConfig(agent_provider="http"), model_provider=BrokenProvider()
        ),
    )
    failed = [job for job in outcome.final_states["jobs"] if job["status"] == "FAILED"]
    assert len(failed) == len(outcome.model_calls) == 1
    assert failed[0]["error_code"] == outcome.model_calls[0]["error_code"] == "MODEL_TIMEOUT"
    assert outcome.final_states["loops"] == []
