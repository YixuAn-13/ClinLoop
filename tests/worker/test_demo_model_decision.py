import asyncio
import json
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from apps.api.app import db
from apps.api.app.db_models import AgentRunRow, Encounter, OpenLoopRow, WorkflowJobRow
from apps.api.app.main import create_app
from apps.api.app.repositories import PatientRepository
from apps.api.app.settings import get_settings
from apps.worker.worker.demo_runtime import handle_event
from apps.worker.worker.jobs import run_pending
from apps.worker.worker.providers import DecisionProviderError, StructuredHTTPDecisionProvider
from packages.contracts import ActorRef, ClinicalEvent, EventType, utcnow
from packages.contracts.runtime import ModelIntentRequest

OPTION = {"item_key": "SPEC-A:BLOOD_CULTURE", "label": "跟进本次血培养结果"}
OTHER = {"item_key": "SPEC-B:URINE_CULTURE", "label": "跟进本次尿培养结果"}
ENDPOINT = "http://127.0.0.1:8888/v1/chat/completions"
MODEL = "local-demo-model"


def provider(handler, *, timeout_seconds=1):
    return StructuredHTTPDecisionProvider(
        ENDPOINT, MODEL, "", timeout_seconds=timeout_seconds, transport=httpx.MockTransport(handler)
    )


def model_response(item_key):
    content = json.dumps({"item_key": item_key})
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def test_http_contract_sends_only_synthetic_note_and_registered_options():
    def respond(request):
        assert str(request.url) == ENDPOINT
        assert "Authorization" not in request.headers
        body = json.loads(request.content)
        assert body["model"] == MODEL
        assert body["max_completion_tokens"] <= 256
        assert not body["stream"]
        assert set(body["response_format"]["json_schema"]["schema"]["properties"]) == {"item_key"}
        assert json.loads(body["messages"][1]["content"]) == {
            "note_text": "等待血培养报告",
            "followup_options": [OPTION],
        }
        return model_response(OPTION["item_key"])

    request = ModelIntentRequest(note_text="等待血培养报告", followup_options=[OPTION])
    result = asyncio.run(provider(respond).decide(request))
    assert result.item_key == OPTION["item_key"]
    assert result.duration_ms >= 0
    assert result.input_tokens is None


@pytest.mark.parametrize(
    ("response", "code"),
    [
        (lambda: model_response(OTHER["item_key"]), "MODEL_SELECTION_INVALID"),
        (lambda: model_response(f" {OPTION['item_key']} "), "MODEL_SCHEMA_INVALID"),
        (lambda: httpx.Response(401, text="remote secret"), "MODEL_HTTP_ERROR"),
        (
            lambda: httpx.Response(
                200, json={"choices": [{"message": {"refusal": "remote secret"}}]}
            ),
            "MODEL_REFUSAL",
        ),
        (
            lambda: httpx.Response(
                200,
                json={"choices": [{"message": {"content": '{"item_key":null,"goal":"invented"}'}}]},
            ),
            "MODEL_SCHEMA_INVALID",
        ),
    ],
)
def test_model_errors_are_typed_and_do_not_return_an_empty_success(response, code):
    request = ModelIntentRequest(note_text="等待血培养报告", followup_options=[OPTION])
    with pytest.raises(DecisionProviderError, match=f"^{code}$"):
        asyncio.run(provider(lambda _: response()).decide(request))


def test_timeout_cancels_the_request():
    async def hang(_request):
        await asyncio.sleep(10)

    request = ModelIntentRequest(note_text="等待血培养报告", followup_options=[OPTION])
    with pytest.raises(DecisionProviderError, match="^MODEL_TIMEOUT$"):
        asyncio.run(provider(hang, timeout_seconds=0.05).decide(request))


@pytest.fixture
def demo(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'model.sqlite3').as_posix()}"
    for name, value in {
        "DATABASE_URL": url,
        "DEMO_RUNTIME_ENABLED": "true",
        "CLINLOOP_DECISION_MODE": "http",
        "CLINLOOP_MODEL_ENDPOINT": ENDPOINT,
        "CLINLOOP_MODEL_NAME": MODEL,
        "CLINLOOP_MODEL_API_KEY": "",
    }.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    db.reset_shared_engine()
    engine = db.build_engine(url)
    db.create_schema(engine)
    with db.session_scope(engine) as session:
        for pid, eid, option in (("P-A", "ENC-A", OPTION), ("P-B", "ENC-B", OTHER)):
            PatientRepository(session).ensure(patient_id=pid, encounter_id=eid, display_name=pid)
            session.get(Encounter, eid).payload = {"followup_options": [option]}
    try:
        with TestClient(create_app()) as client:
            yield client, engine
    finally:
        engine.dispose()
        db.reset_shared_engine()
        get_settings.cache_clear()


def publish(client, event_id, *, option=OPTION, lab=False, status=202):
    when = utcnow() - timedelta(minutes=1)
    actor = (
        ActorRef(actor_id="LAB-001", role="LABORATORY")
        if lab
        else ActorRef(actor_id="DR-001", role="PHYSICIAN")
    )
    event = ClinicalEvent(
        event_id=event_id,
        patient_id="P-A",
        encounter_id="ENC-A",
        payload_ref=f"SRC-{event_id}",
        event_type=EventType.LAB_RESULT_CREATED if lab else EventType.NOTE_CREATED,
        actor=actor,
        event_time=when,
        source_time=when,
        payload={"item_key": option["item_key"]}
        if lab
        else {"text": "等待血培养报告", "followup_options": [option]},
    )
    response = client.post(
        "/api/v1/events",
        json=event.model_dump(mode="json"),
        headers={
            "X-Actor-Id": actor.actor_id,
            "X-Actor-Role": actor.role,
        },
    )
    assert response.status_code == status, response.text


def test_rejects_another_encounters_option_and_a_changed_label(demo):
    client, _engine = demo
    publish(client, "OTHER", option=OTHER, status=422)
    publish(client, "LABEL", option={**OPTION, "label": "Forged"}, status=422)


def test_http_preparation_releases_write_lock_and_survives_application_retry(demo):
    client, engine = demo
    publish(client, "NOTE")
    calls = 0

    def respond(_request):
        nonlocal calls
        calls += 1
        # The independent API request needs its own SQLite write lock while this call is in flight.
        publish(client, "LAB", lab=True)
        return model_response(OPTION["item_key"])

    model = provider(respond)

    def fail_once(_session, _event):
        raise RuntimeError("Synthetic processing error after model selection")

    assert run_pending(engine, fail_once, model_provider=model, limit=1) == 1
    with db.session_scope(engine) as session:
        queue_row = session.get(WorkflowJobRow, "NOTE")
        assert queue_row.status == "PENDING"
        assert (queue_row.decision_mode, queue_row.model_name) == ("http", MODEL)
        assert queue_row.model_decision["item_key"] == OPTION["item_key"]
    restarted = db.build_engine(engine.url.render_as_string(hide_password=False))
    try:
        assert run_pending(restarted, handle_event, model_provider=model) == 2
    finally:
        restarted.dispose()
    assert calls == 1
    with db.session_scope(engine) as session:
        loop = session.scalar(select(OpenLoopRow))
        assert loop.state == "RESULT_AVAILABLE"
        assert loop.goal == OPTION["label"]
        runs = session.scalars(select(AgentRunRow).order_by(AgentRunRow.started_at)).all()
        assert [run.payload["decision_mode"] for run in runs] == ["http", "http"]
        assert len(runs[0].payload["model_calls"]) == 1
        assert runs[1].payload["model_calls"] == []


def test_remote_refusal_does_not_fall_back_or_retry_model(demo):
    client, engine = demo
    publish(client, "NOTE")
    model = provider(
        lambda _: httpx.Response(200, json={"choices": [{"message": {"refusal": "private"}}]})
    )
    assert run_pending(engine, handle_event, model_provider=model) == 1
    assert run_pending(engine, handle_event, model_provider=model) == 0
    with db.session_scope(engine) as session:
        job = session.get(WorkflowJobRow, "NOTE")
        assert (job.status, job.last_error, job.attempts) == ("FAILED", "MODEL_REFUSAL", 1)
        assert session.scalar(select(OpenLoopRow)) is None


def test_valid_model_abstention_is_a_success_without_any_wait(demo):
    client, engine = demo
    publish(client, "NOTE")
    assert (
        run_pending(engine, handle_event, model_provider=provider(lambda _: model_response(None)))
        == 1
    )
    with db.session_scope(engine) as session:
        job = session.get(WorkflowJobRow, "NOTE")
        assert job.status == "DONE" and job.last_error is None
        assert job.model_decision["item_key"] is None
        assert session.scalar(select(OpenLoopRow)) is None
        run = session.scalar(select(AgentRunRow))
        assert run.loop_id is None
        assert len(run.payload["model_calls"]) == 1


def test_an_interrupted_http_request_is_not_silently_sent_twice(demo):
    client, engine = demo
    publish(client, "NOTE")
    calls = 0

    async def interrupted(_request):
        nonlocal calls
        calls += 1
        raise asyncio.CancelledError

    model = provider(interrupted)
    with pytest.raises(asyncio.CancelledError):
        run_pending(engine, handle_event, model_provider=model)
    assert run_pending(engine, handle_event, model_provider=model) == 0
    with db.session_scope(engine) as session:
        job = session.get(WorkflowJobRow, "NOTE")
        assert (job.status, job.attempts) == ("PENDING", 0)
        assert job.model_decision["state"] == "IN_FLIGHT"
        job.model_decision = {**job.model_decision, "expires_at": 0}
    assert run_pending(engine, handle_event, model_provider=model) == 1
    assert calls == 1
    with db.session_scope(engine) as session:
        job = session.get(WorkflowJobRow, "NOTE")
        assert (job.status, job.last_error, job.attempts) == ("FAILED", "MODEL_INTERRUPTED", 1)


def test_http_job_does_not_fall_back_when_worker_config_changes(demo):
    client, engine = demo
    publish(client, "NOTE")
    assert run_pending(engine, handle_event) == 1
    with db.session_scope(engine) as session:
        job = session.get(WorkflowJobRow, "NOTE")
        assert (job.status, job.last_error, job.decision_mode) == (
            "FAILED",
            "MODEL_CONFIG_MISMATCH",
            "http",
        )
        assert session.scalar(select(OpenLoopRow)) is None
