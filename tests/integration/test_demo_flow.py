from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from apps.api.app import db
from apps.api.app.main import create_app
from apps.api.app.repositories import PatientRepository
from apps.api.app.settings import get_settings
from packages.contracts import ActorRef, ClinicalEvent, EventType, utcnow


@pytest.fixture
def demo(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'demo.sqlite3').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("DEMO_RUNTIME_ENABLED", "true")
    get_settings.cache_clear()
    db.reset_shared_engine()
    engine = db.build_engine(url)
    db.create_schema(engine)
    with db.session_scope(engine) as session:
        for patient, encounter in (("A", "VA"), ("B", "VB"), ("A", "VA-OTHER")):
            PatientRepository(session).ensure(
                patient_id=patient, encounter_id=encounter, display_name=patient
            )
    try:
        with TestClient(create_app()) as client:
            yield client, engine
    finally:
        engine.dispose()
        db.reset_shared_engine()
        get_settings.cache_clear()


def event(event_id, kind, *, patient="A", encounter=None, owner="DR-001", minute=0, **payload):
    now = utcnow() - timedelta(hours=1) + timedelta(minutes=minute)
    lab = kind is EventType.LAB_RESULT_CREATED
    return ClinicalEvent(
        event_id=event_id,
        event_type=kind,
        patient_id=patient,
        encounter_id=encounter or f"V{patient}",
        event_time=now,
        source_time=now,
        payload_ref=f"SRC-{event_id}",
        actor=ActorRef(
            actor_id="LAB-001" if lab else owner, role="LABORATORY" if lab else "PHYSICIAN"
        ),
        payload=payload,
    )


def submit(client, record, *, status=202):
    response = client.post(
        "/api/v1/events",
        json=record.model_dump(mode="json"),
        headers={"X-Actor-Id": record.actor.actor_id, "X-Actor-Role": record.actor.role},
    )
    assert response.status_code == status, response.text


def drain(engine):
    from apps.worker.worker.demo_runtime import handle_event
    from apps.worker.worker.runner import run_pending

    while run_pending(engine, handle_event):
        pass


def worklist(client, doctor="DR-001"):
    response = client.get("/api/v1/worklist", headers={"X-Actor-Id": doctor})
    assert response.status_code == 200, response.text
    return response.json()


def test_clean_database_has_empty_worklist(demo):
    client, _engine = demo
    assert worklist(client) == []


def test_console_can_restore_plan_result_and_followup_from_worklist(demo):
    client, engine = demo
    assert client.get("/api/v1/demo/status").json() == {
        "enabled": True,
        "mode": "scripted",
        "model": None,
    }
    submit(
        client,
        event("NOTE", EventType.NOTE_CREATED, item_key="S-A:BLOOD_CULTURE", text="原查房计划"),
    )
    submit(
        client,
        event(
            "OTHER-OWNER",
            EventType.NOTE_CREATED,
            patient="B",
            owner="DR-002",
            item_key="B:TEST",
            text="其他医生",
        ),
    )
    drain(engine)
    pending = client.get("/api/v1/worklist/waiting").json()
    assert [(row["patient_id"], row["item_key"], row["plan_text"]) for row in pending] == [
        ("A", "S-A:BLOOD_CULTURE", "原查房计划")
    ]
    submit(
        client,
        event(
            "LAB",
            EventType.LAB_RESULT_CREATED,
            minute=1,
            item_key="S-A:BLOOD_CULTURE",
            text="合成结果已回",
        ),
    )
    drain(engine)
    ready = worklist(client)[0]
    assert ready["loop_id"] == pending[0]["loop_id"]
    assert ready["result_summary"] == "合成结果已回"
    assert ready["plan_text"] == "原查房计划"
    assert ready["next_item_key"] == "S-A:SUSCEPTIBILITY"
    assert client.get("/api/v1/worklist/waiting").json() == []


@pytest.mark.parametrize(
    ("missing", "expected"),
    [
        ("ORDER", "PLAN_WITHOUT_ORDER"),
        ("EXECUTION", "ORDER_WITHOUT_EXECUTION"),
        ("RESPONSE", "RESULT_WITHOUT_ACKNOWLEDGEMENT"),
        ("HANDOFF", "LOOP_MISSING_FROM_HANDOFF"),
        (None, None),
        ("AFTER_CUTOFF", "PLAN_WITHOUT_ORDER"),
    ],
)
def test_workflow_records_and_handoff_checks_are_scoped_and_evidence_backed(
    demo, missing, expected
):
    client, engine = demo
    item = "S-A:TEST"
    note = event(
        "PLAN", EventType.NOTE_CREATED, item_key=item, text="复查后跟进", handoff_required=True
    )
    note.payload["expected_by"] = (note.event_time + timedelta(minutes=7)).isoformat()
    submit(client, note)
    for stage, minute in (("ORDER", 1), ("EXECUTION", 2)):
        if stage == missing:
            submit(
                client,
                event(
                    "OTHER-" + stage,
                    EventType.ORDER_UPDATED,
                    minute=minute,
                    encounter="VA-OTHER",
                    stage=stage,
                    item_key=item,
                    text="另一次就诊",
                ),
            )
            continue
        if missing == "AFTER_CUTOFF" and stage == "ORDER":
            minute = 10
        submit(
            client,
            event(
                stage,
                EventType.ORDER_UPDATED,
                minute=minute,
                stage=stage,
                item_key=item,
                text=stage + " source",
            ),
        )
    submit(
        client, event("RESULT", EventType.LAB_RESULT_CREATED, minute=4, item_key=item, text="结果")
    )
    if missing != "RESPONSE":
        submit(
            client,
            event(
                "RESPONSE",
                EventType.PROGRESS_NOTE_CREATED,
                minute=6,
                acknowledges_event_id="RESULT",
                text="已确认",
            ),
        )
    drain(engine)
    submit(
        client,
        event(
            "CHECK",
            EventType.HANDOFF_STARTED,
            minute=8,
            item_keys=[] if missing == "HANDOFF" else [item],
        ),
    )
    drain(engine)
    findings = client.get("/api/v1/patients/A/findings").json()
    assert [finding["finding_type"] for finding in findings] == ([expected] if expected else [])
    for finding in findings:
        assert finding["requires_review"] and finding["searched_sources"]
        for evidence_id in finding["supporting_evidence"]:
            assert (
                client.get(f"/api/v1/evidence/{evidence_id}/source").json()["encounter_id"] == "VA"
            )
    loop_id = client.get("/api/v1/patients/A/loops").json()[0]["loop_id"]
    evidence = client.get(f"/api/v1/loops/{loop_id}").json()["evidence"]
    assert any(node["source_id"] == "SRC-EXECUTION" for node in evidence) == (
        missing != "EXECUTION"
    )


def test_handoff_before_deadline_does_not_turn_wait_into_a_gap(demo):
    client, engine = demo
    note = event("PLAN", EventType.NOTE_CREATED, item_key="S-A:TEST", text="复查后跟进")
    note.payload["expected_by"] = (note.event_time + timedelta(minutes=30)).isoformat()
    submit(client, note)
    submit(client, event("CHECK", EventType.HANDOFF_STARTED, minute=8, item_keys=["S-A:TEST"]))
    drain(engine)
    assert client.get("/api/v1/patients/A/findings").json() == []


def test_interleaved_patients_resume_twice_and_handoff_after_worker_restart(demo):
    client, engine = demo
    submit(
        client,
        event("N-A", EventType.NOTE_CREATED, item_key="S-A:BLOOD_CULTURE", text="等待复查结果"),
    )
    submit(
        client,
        event(
            "N-B", EventType.NOTE_CREATED, patient="B", item_key="S-B:TEST", text="等待 B 的检查"
        ),
    )
    drain(engine)
    assert worklist(client) == []

    submit(
        client,
        event(
            "L-OTHER",
            EventType.LAB_RESULT_CREATED,
            encounter="VA-OTHER",
            minute=1,
            item_key="S-A:BLOOD_CULTURE",
        ),
    )
    submit(
        client,
        event("L-WRONG", EventType.LAB_RESULT_CREATED, minute=1, item_key="S-OTHER:BLOOD_CULTURE"),
    )
    submit(
        client,
        event("L-B", EventType.LAB_RESULT_CREATED, patient="B", minute=1, item_key="S-B:TEST"),
    )
    drain(engine)
    assert [item["patient_id"] for item in worklist(client)] == ["B"]
    assert worklist(client, "DR-999") == []

    first = event("L-A", EventType.LAB_RESULT_CREATED, minute=2, item_key="S-A:BLOOD_CULTURE")
    submit(client, first)
    submit(client, first, status=409)
    drain(engine)
    a = next(item for item in worklist(client) if item["patient_id"] == "A")
    assert len(worklist(client)) == 2
    response = client.get(f"/api/v1/evidence/{a['result_evidence_id']}/source")
    assert response.status_code == 200, response.text
    assert response.json()["event_id"] == "L-A"

    submit(
        client,
        event(
            "P-A",
            EventType.PROGRESS_NOTE_CREATED,
            minute=3,
            loop_id=a["loop_id"],
            acknowledges_event_id="L-A",
            next_item_key="S-A:SUSCEPTIBILITY",
            text="已确认，等待药敏",
        ),
    )
    drain(engine)
    assert [item["patient_id"] for item in worklist(client)] == ["B"]

    submit(
        client, event("L-A2", EventType.LAB_RESULT_CREATED, minute=4, item_key="S-A:SUSCEPTIBILITY")
    )
    assert all(item["result_event_id"] != "L-A2" for item in worklist(client))
    restarted = db.build_engine(engine.url.render_as_string(hide_password=False))
    try:
        drain(restarted)
    finally:
        restarted.dispose()
    followup = next(item for item in worklist(client) if item["patient_id"] == "A")
    assert followup["result_event_id"] == "L-A2"
    assert followup["loop_id"] != a["loop_id"]
    trace = client.get(f"/api/v1/loops/{followup['loop_id']}/trace").json()
    assert any(run["resumed_from_run_id"] and run["tool_calls"] for run in trace)

    draft = client.post("/api/v1/patients/A/handoff/draft", params={"encounter_id": "VA"})
    assert draft.status_code == 200, draft.text
    assert followup["loop_id"] in draft.json()["loop_ids"]
    assert a["loop_id"] not in draft.json()["loop_ids"]
    assert followup["result_evidence_id"] in draft.json()["evidence_ids"]


def test_result_ingested_before_plan_worker_creates_one_reminder(demo):
    client, engine = demo
    submit(client, event("L-FIRST", EventType.LAB_RESULT_CREATED, minute=-2, item_key="S-A:TEST"))
    drain(engine)
    submit(client, event("N-LATE", EventType.NOTE_CREATED, item_key="S-A:TEST", text="等待结果"))
    drain(engine)
    assert [item["result_event_id"] for item in worklist(client)] == ["L-FIRST"]


def test_ambiguous_preexisting_results_preserve_plan_and_expose_conflict(demo):
    client, engine = demo
    submit(client, event("L-1", EventType.LAB_RESULT_CREATED, minute=-3, item_key="S-A:TEST"))
    submit(client, event("L-2", EventType.LAB_RESULT_CREATED, minute=-2, item_key="S-A:TEST"))
    drain(engine)
    submit(client, event("N", EventType.NOTE_CREATED, item_key="S-A:TEST", text="等待结果"))
    drain(engine)
    status = client.get("/api/v1/events/N/processing").json()
    assert (status["status"], status["diagnostic"]) == ("DONE", "AMBIGUOUS_RESULT")
    loops = client.get("/api/v1/patients/A/loops").json()
    assert len(loops) == 1 and loops[0]["state"] == "WAITING_EVENT"
    trace = client.get(f"/api/v1/loops/{loops[0]['loop_id']}/trace").json()
    assert trace[-1]["stop_reason"] == "CONFLICTED_EVIDENCE"
    submit(
        client,
        event(
            "P-BLOCKED",
            EventType.PROGRESS_NOTE_CREATED,
            minute=1,
            loop_id=loops[0]["loop_id"],
            acknowledges_event_id="L-1",
        ),
        status=409,
    )
    submit(
        client,
        event(
            "P-GENERIC-BLOCKED",
            EventType.PROGRESS_NOTE_CREATED,
            minute=1,
            acknowledges_event_id="L-1",
        ),
    )
    drain(engine)
    blocked = client.get("/api/v1/events/P-GENERIC-BLOCKED/processing").json()
    assert (blocked["status"], blocked["last_error"]) == ("FAILED", "ACKNOWLEDGEMENT_BLOCKED")
    submit(client, event("L-3", EventType.LAB_RESULT_CREATED, minute=1, item_key="S-A:TEST"))
    drain(engine)
    assert worklist(client) == []


def test_existing_susceptibility_result_satisfies_new_wait_immediately(demo):
    client, engine = demo
    submit(
        client, event("N", EventType.NOTE_CREATED, item_key="SPEC:BLOOD_CULTURE", text="等待结果")
    )
    drain(engine)
    submit(
        client,
        event("L-CULTURE", EventType.LAB_RESULT_CREATED, minute=1, item_key="SPEC:BLOOD_CULTURE"),
    )
    submit(
        client,
        event("L-SUSC", EventType.LAB_RESULT_CREATED, minute=2, item_key="SPEC:SUSCEPTIBILITY"),
    )
    drain(engine)
    assert [item["result_event_id"] for item in worklist(client)] == ["L-CULTURE"]
    submit(
        client,
        event(
            "P",
            EventType.PROGRESS_NOTE_CREATED,
            minute=3,
            loop_id=worklist(client)[0]["loop_id"],
            acknowledges_event_id="L-CULTURE",
            next_item_key="SPEC:SUSCEPTIBILITY",
        ),
    )
    drain(engine)
    assert [item["result_event_id"] for item in worklist(client)] == ["L-SUSC"]


def test_confirmation_available_at_result_investigation_suppresses_reminder(demo):
    client, engine = demo
    submit(client, event("N", EventType.NOTE_CREATED, item_key="S-A:TEST", text="等待结果"))
    drain(engine)
    submit(client, event("L", EventType.LAB_RESULT_CREATED, minute=2, item_key="S-A:TEST"))
    submit(
        client,
        event(
            "P",
            EventType.PROGRESS_NOTE_CREATED,
            minute=3,
            acknowledges_event_id="L",
            text="已确认原结果",
        ),
    )
    drain(engine)
    assert worklist(client) == []
    loops = client.get("/api/v1/patients/A/loops").json()
    assert [loop["state"] for loop in loops] == ["ACKNOWLEDGED"]


def test_demo_requires_valid_encounter_and_consistent_clinician_identity(demo):
    client, _engine = demo
    submit(
        client,
        event(
            "MISSING", EventType.NOTE_CREATED, encounter="UNKNOWN", item_key="A:TEST", text="计划"
        ),
        status=422,
    )
    record = event(
        "WRONG-DOCTOR", EventType.NOTE_CREATED, owner="DR-999", item_key="A:TEST", text="计划"
    )
    response = client.post(
        "/api/v1/events",
        json=record.model_dump(mode="json"),
        headers={"X-Actor-Id": "DR-001", "X-Actor-Role": "PHYSICIAN"},
    )
    assert response.status_code == 403, response.text


def test_demo_rejects_untrusted_lab_actor(demo):
    client, _engine = demo
    record = event("L-UNTRUSTED", EventType.LAB_RESULT_CREATED, item_key="S-A:TEST")
    record.actor = ActorRef(actor_id="PT-TEST", role="PATIENT")
    submit(client, record, status=403)


@pytest.mark.parametrize(
    "record",
    [
        event("BAD-NOTE", EventType.NOTE_CREATED, item_key="S-A:TEST"),
        event("BAD-KEY", EventType.NOTE_CREATED, item_key=" S-A:TEST ", text="等待"),
        event("BAD-TEXT", EventType.NOTE_CREATED, item_key="S-A:TEST", text="  ", goal="跟进"),
        event("BAD-RESPONSE", EventType.PROGRESS_NOTE_CREATED, acknowledges_event_id=""),
    ],
)
def test_malformed_demo_payload_returns_422(demo, record):
    client, _engine = demo
    submit(client, record, status=422)


def test_compound_confirmation_requires_loop_and_matching_specimen(demo):
    client, engine = demo
    submit(
        client, event("N", EventType.NOTE_CREATED, item_key="SPEC:BLOOD_CULTURE", text="等待结果")
    )
    drain(engine)
    submit(
        client, event("L", EventType.LAB_RESULT_CREATED, minute=1, item_key="SPEC:BLOOD_CULTURE")
    )
    drain(engine)
    loop_id = worklist(client)[0]["loop_id"]
    submit(
        client,
        event(
            "P-NO-LOOP",
            EventType.PROGRESS_NOTE_CREATED,
            minute=2,
            acknowledges_event_id="L",
            next_item_key="SPEC:SUSCEPTIBILITY",
        ),
        status=422,
    )
    submit(
        client,
        event(
            "P-OTHER-SPECIMEN",
            EventType.PROGRESS_NOTE_CREATED,
            minute=2,
            acknowledges_event_id="L",
            loop_id=loop_id,
            next_item_key="OTHER:SUSCEPTIBILITY",
        ),
        status=422,
    )
    assert [item["result_event_id"] for item in worklist(client)] == ["L"]


def test_stale_confirmation_is_rejected(demo):
    client, engine = demo
    submit(client, event("N", EventType.NOTE_CREATED, item_key="SPEC:BLOOD_CULTURE", text="等待"))
    drain(engine)
    submit(
        client, event("L", EventType.LAB_RESULT_CREATED, minute=1, item_key="SPEC:BLOOD_CULTURE")
    )
    drain(engine)
    loop_id = worklist(client)[0]["loop_id"]
    submit(
        client,
        event(
            "P-1",
            EventType.PROGRESS_NOTE_CREATED,
            minute=2,
            loop_id=loop_id,
            acknowledges_event_id="L",
        ),
    )
    drain(engine)
    submit(
        client,
        event(
            "P-STALE",
            EventType.PROGRESS_NOTE_CREATED,
            minute=3,
            loop_id=loop_id,
            acknowledges_event_id="L",
            next_item_key="SPEC:SUSCEPTIBILITY",
        ),
        status=409,
    )


def test_competing_confirmations_report_stale_job_instead_of_silent_success(demo):
    client, engine = demo
    submit(client, event("N", EventType.NOTE_CREATED, item_key="SPEC:BLOOD_CULTURE", text="等待"))
    drain(engine)
    submit(
        client, event("L", EventType.LAB_RESULT_CREATED, minute=1, item_key="SPEC:BLOOD_CULTURE")
    )
    drain(engine)
    loop_id = worklist(client)[0]["loop_id"]
    submit(
        client,
        event(
            "P-1",
            EventType.PROGRESS_NOTE_CREATED,
            minute=2,
            loop_id=loop_id,
            acknowledges_event_id="L",
        ),
    )
    submit(
        client,
        event(
            "P-2",
            EventType.PROGRESS_NOTE_CREATED,
            minute=3,
            loop_id=loop_id,
            acknowledges_event_id="L",
            next_item_key="SPEC:SUSCEPTIBILITY",
        ),
    )
    drain(engine)
    status = client.get("/api/v1/events/P-2/processing").json()
    assert (status["status"], status["last_error"]) == ("FAILED", "ACKNOWLEDGEMENT_STALE")


def test_failed_tool_is_visible_without_creating_a_reminder(demo, monkeypatch):
    from apps.mcp_server.mcp_server.adapters import RepositoryTools
    from packages.contracts.runtime import ToolObservation

    client, engine = demo
    submit(client, event("N", EventType.NOTE_CREATED, item_key="S-A:TEST", text="等待结果"))
    drain(engine)

    def fail_check(self, scope, *, result_event_id):
        return ToolObservation(
            tool_name="get_scoped_progress_notes",
            scope=scope,
            ok=False,
            error_code="QUERY_FAILED",
            records=[],
            searched_sources=[],
        )

    monkeypatch.setattr(RepositoryTools, "get_scoped_progress_notes", fail_check)
    submit(client, event("L", EventType.LAB_RESULT_CREATED, minute=1, item_key="S-A:TEST"))
    drain(engine)
    response = client.get("/api/v1/events/L/processing").json()
    assert response["status"] == "FAILED"
    assert response["last_error"] == "QUERY_FAILED"
    assert response["attempts"] == 3
    assert worklist(client) == []


def test_ambiguous_response_never_closes_multiple_waits(demo):
    client, engine = demo
    for name in ("N-1", "N-2"):
        submit(client, event(name, EventType.NOTE_CREATED, item_key="S-A:TEST", text="等待结果"))
    drain(engine)
    submit(client, event("L", EventType.LAB_RESULT_CREATED, minute=1, item_key="S-A:TEST"))
    submit(
        client,
        event(
            "P",
            EventType.PROGRESS_NOTE_CREATED,
            minute=2,
            acknowledges_event_id="L",
            text="已确认结果",
        ),
    )
    drain(engine)
    assert len(worklist(client)) == 2
    status = client.get("/api/v1/events/P/processing").json()
    assert (status["status"], status["last_error"]) == ("FAILED", "AMBIGUOUS_ACKNOWLEDGEMENT")


def test_ambiguous_response_does_not_close_another_wait_after_explicit_confirmation(demo):
    from apps.worker.worker.demo_runtime import handle_event
    from apps.worker.worker.runner import run_pending

    client, engine = demo
    for name in ("N-1", "N-2"):
        submit(client, event(name, EventType.NOTE_CREATED, item_key="S-A:TEST", text="等待结果"))
    drain(engine)
    submit(client, event("L", EventType.LAB_RESULT_CREATED, minute=1, item_key="S-A:TEST"))
    drain(engine)
    selected = worklist(client)[0]["loop_id"]
    submit(
        client,
        event("P-GENERIC", EventType.PROGRESS_NOTE_CREATED, minute=2, acknowledges_event_id="L"),
    )
    run_pending(engine, handle_event, limit=1)
    submit(
        client,
        event(
            "P-EXPLICIT",
            EventType.PROGRESS_NOTE_CREATED,
            minute=3,
            acknowledges_event_id="L",
            loop_id=selected,
        ),
    )
    drain(engine)
    assert len(worklist(client)) == 1
    status = client.get("/api/v1/events/P-GENERIC/processing").json()
    assert (status["status"], status["last_error"]) == ("FAILED", "AMBIGUOUS_ACKNOWLEDGEMENT")


@pytest.mark.parametrize("before_result_processed", [True, False])
def test_generic_response_closes_only_the_acting_doctors_wait(demo, before_result_processed):
    client, engine = demo
    submit(client, event("N-1", EventType.NOTE_CREATED, item_key="S-A:TEST", text="等待结果"))
    submit(
        client,
        event("N-2", EventType.NOTE_CREATED, owner="DR-002", item_key="S-A:TEST", text="等待结果"),
    )
    drain(engine)
    submit(client, event("L", EventType.LAB_RESULT_CREATED, minute=1, item_key="S-A:TEST"))
    if not before_result_processed:
        drain(engine)
    submit(
        client,
        event("P", EventType.PROGRESS_NOTE_CREATED, minute=2, acknowledges_event_id="L"),
    )
    drain(engine)
    assert worklist(client, "DR-001") == []
    assert [item["result_event_id"] for item in worklist(client, "DR-002")] == ["L"]
    assert client.get("/api/v1/events/P/processing").json()["status"] == "DONE"


def test_untrusted_existing_result_cannot_be_used_as_evidence(demo):
    from apps.api.app.repositories import ClinicalEventRepository

    client, engine = demo
    bogus = event("L-BOGUS", EventType.LAB_RESULT_CREATED, item_key="S-A:TEST")
    bogus.actor = ActorRef(actor_id="PATIENT", role="PATIENT")
    with db.session_scope(engine) as session:
        ClinicalEventRepository(session).add(bogus)
    submit(client, event("N", EventType.NOTE_CREATED, item_key="S-A:TEST", text="等待结果"))
    drain(engine)
    assert worklist(client) == []


def test_trace_references_trigger_result_when_query_finds_another_first(demo):
    client, engine = demo
    submit(client, event("N", EventType.NOTE_CREATED, item_key="S-A:TEST", text="等待结果"))
    drain(engine)
    submit(client, event("L-TRIGGER", EventType.LAB_RESULT_CREATED, minute=2, item_key="S-A:TEST"))
    submit(client, event("L-OLDER", EventType.LAB_RESULT_CREATED, minute=1, item_key="S-A:TEST"))
    drain(engine)
    ready = worklist(client)[0]
    assert ready["result_event_id"] == "L-TRIGGER"
    trace = client.get(f"/api/v1/loops/{ready['loop_id']}/trace").json()
    lab_calls = [
        call
        for run in trace
        for call in run["tool_calls"]
        if call["tool_name"] == "get_scoped_labs"
    ]
    assert lab_calls[-1]["result_ref"] == "L-TRIGGER"


def test_explicit_response_must_reference_a_result_in_the_wait_scope(demo):
    client, engine = demo
    submit(client, event("N", EventType.NOTE_CREATED, item_key="S-A:TEST", text="等待结果"))
    drain(engine)
    loop_id = client.get("/api/v1/patients/A/loops").json()[0]["loop_id"]
    submit(
        client, event("L-WRONG", EventType.LAB_RESULT_CREATED, minute=1, item_key="S-OTHER:TEST")
    )
    submit(
        client,
        event(
            "P-WRONG",
            EventType.PROGRESS_NOTE_CREATED,
            minute=2,
            acknowledges_event_id="L-WRONG",
            loop_id=loop_id,
        ),
        status=422,
    )


def test_demo_driver_runs_real_events_and_returns_traceable_draft(demo, capsys):
    from packages.fixtures.live import seed_live_cases
    from scripts.run_demo import run_demo

    client, engine = demo
    with db.session_scope(engine) as session:
        seed_live_cases(session)

    class WorkerAfterEvent:
        def get(self, *args, **kwargs):
            return client.get(*args, **kwargs)

        def post(self, *args, **kwargs):
            response = client.post(*args, **kwargs)
            if args[0] == "/api/v1/events" and response.status_code == 202:
                drain(engine)
            return response

    result = run_demo(WorkerAfterEvent(), auto=True, timeout=3)
    assert result["handoff"]["status"] == "DRAFT"
    assert result["followup"]["result_event_id"] == "EVT-DEMO-A-SUSCEPTIBILITY"
    assert result["followup"]["result_evidence_id"] in result["handoff"]["evidence_ids"]
    assert result["handoff"]["background"].count("今天复查血培养，结果出来后再决定下一步。") == 1
    assert "EVT-DEMO-B-RESULT" in capsys.readouterr().out


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_demo_driver_requires_finite_positive_timeout(timeout):
    from scripts.run_demo import run_demo

    with pytest.raises(ValueError, match="timeout"):
        run_demo(None, auto=True, timeout=timeout)
