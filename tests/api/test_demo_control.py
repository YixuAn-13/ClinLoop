import pytest
from fastapi.testclient import TestClient

from apps.api.app import db
from apps.api.app.main import create_app
from apps.api.app.settings import get_settings
from apps.worker.worker.demo_runtime import handle_event
from apps.worker.worker.jobs import run_pending
from packages.fixtures.live import seed_live_cases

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
            from packages.contracts import utcnow
            from packages.fixtures.live import demo_events

            ready = client.get("/api/v1/worklist").json()
            first = next(item for item in ready if item["patient_id"] == "P-1001")
            record = demo_events(utcnow())[5]
            record.event_id = "EVT-MANUAL-CONFIRM"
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

    response = client.post(f"{PATH}/reset")
    assert response.status_code == 200, response.text
    assert response.json()["current_step"] == 0
    assert client.get("/api/v1/worklist").json() == []
    assert client.post(f"{PATH}/step").json()["step"] == 1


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
