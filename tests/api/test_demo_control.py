from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from apps.api.app import db
from apps.api.app.main import create_app
from apps.api.app.settings import get_settings
from apps.worker.worker.demo_runtime import handle_event
from apps.worker.worker.jobs import run_pending
from packages.contracts import utcnow
from packages.fixtures.live import demo_events, seed_live_cases
from packages.fixtures.seed import seed_demo_case

PATH = "/api/v1/demo/scenario"


@pytest.fixture
def scenario(tmp_path, monkeypatch, request):
    filename, enabled = getattr(request, "param", ("demo-test.sqlite3", "true"))
    url = f"sqlite+pysqlite:///{(tmp_path / filename).as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("DEMO_RUNTIME_ENABLED", enabled)
    get_settings.cache_clear()
    db.reset_shared_engine()
    engine = db.build_engine(url)
    db.create_schema(engine)
    with db.session_scope(engine) as session:
        seed_live_cases(session)
    try:
        with TestClient(create_app()) as client:
            yield client, engine
    finally:
        engine.dispose()
        db.reset_shared_engine()
        get_settings.cache_clear()


@pytest.mark.parametrize("manual_confirmation", [False, True])
def test_scenario_processes_all_seven_steps_and_can_reset(scenario, manual_confirmation):
    client, engine = scenario
    assert client.get(f"{PATH}/state").json()["current_step"] == 0
    assert client.post(f"{PATH}/step", json={"step": 2}).status_code == 409

    for number in range(1, 8):
        if number == 5 and manual_confirmation:
            ready = client.get("/api/v1/worklist").json()
            first = next(item for item in ready if item["patient_id"] == "P-1001")
            record = demo_events(utcnow())[5]
            record.event_id = "EVT-MANUAL-CONFIRM"
            record.source_time = utcnow()
            record.event_time = record.source_time
            record.payload["loop_id"] = first["loop_id"]
            assert (
                client.post("/api/v1/events", json=record.model_dump(mode="json")).status_code
                == 202
            )
            assert run_pending(engine, handle_event)

        response = client.post(f"{PATH}/step", json={"step": number})
        assert response.status_code == 200, response.text
        if number == 4:
            assert response.json()["duplicate_check_status"] == 409
        if number == 5 and manual_confirmation:
            assert response.json()["event_ids"] == ["EVT-MANUAL-CONFIRM"]
        while run_pending(engine, handle_event):
            pass
        assert client.get(f"{PATH}/state").json()["current_step"] == number
        repeated = client.post(f"{PATH}/step", json={"step": number})
        assert repeated.status_code == 200, repeated.text
        assert repeated.json()["event_ids"] == response.json()["event_ids"]

    if manual_confirmation:
        timeline = client.get("/api/v1/patients/P-1001/timeline").json()
        event_ids = [event["event_id"] for event in timeline["entries"]]
        assert event_ids.index("EVT-MANUAL-CONFIRM") < event_ids.index("EVT-DEMO-A-SUSCEPTIBILITY")

    response = client.post(f"{PATH}/reset")
    assert response.status_code == 200, response.text
    assert response.json()["current_step"] == 0
    assert client.get("/api/v1/worklist").json() == []
    assert client.post(f"{PATH}/step").json()["step"] == 1


def test_legacy_seed_requires_a_reset_before_live_advancement(scenario):
    client, engine = scenario
    with db.session_scope(engine) as session:
        seed_demo_case(session)

    stalled = client.post(f"{PATH}/step")
    assert stalled.status_code == 409, stalled.text
    assert "EVT-1001" in stalled.json()["detail"]
    assert "reset" in stalled.json()["detail"].lower()
    assert client.post(f"{PATH}/reset").json()["current_step"] == 0
    assert client.post(f"{PATH}/step").json()["step"] == 1


def test_concurrent_handoff_step_reuses_one_draft(scenario):
    client, engine = scenario
    for step in range(1, 7):
        response = client.post(f"{PATH}/step", json={"step": step})
        assert response.status_code == 200, response.text
        while run_pending(engine, handle_event):
            pass

    start = Barrier(2)

    def open_handoff():
        start.wait(timeout=5)
        return client.post(f"{PATH}/step", json={"step": 7})

    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(open_handoff) for _ in range(2)]
        first, second = [request.result(timeout=10) for request in requests]
    assert first.status_code == second.status_code == 200, (first.text, second.text)
    assert first.json()["handoff_id"] == second.json()["handoff_id"]


@pytest.mark.parametrize("scenario", [("existing.sqlite3", "true")], indirect=True)
def test_reset_refuses_other_databases(scenario):
    client, _ = scenario
    assert client.post(f"{PATH}/reset").status_code == 403


@pytest.mark.parametrize("scenario", [("demo-test.sqlite3", "false")], indirect=True)
def test_scenario_endpoints_are_hidden_when_demo_is_disabled(scenario):
    client, _ = scenario
    assert client.get(f"{PATH}/state").status_code == 404
    assert client.post(f"{PATH}/step").status_code == 404
    assert client.post(f"{PATH}/reset").status_code == 404
