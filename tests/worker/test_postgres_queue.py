"""Opt-in queue checks against a dedicated PostgreSQL database."""

from __future__ import annotations

import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, make_url, text
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from apps.api.app import db
from apps.api.app.db_models import Patient, WorkflowJobRow
from apps.api.app.dependencies import get_session
from apps.api.app.main import create_app
from apps.api.app.repositories import ClinicalEventRepository, PatientRepository
from apps.api.app.settings import get_settings
from apps.worker.worker.demo_runtime import handle_event
from apps.worker.worker.jobs import enqueue_event, run_pending
from packages.contracts import ActorRef, ClinicalEvent, EventType, utcnow


@pytest.fixture
def postgres_engine(monkeypatch) -> Iterator[Engine]:
    postgres_url = os.environ.get("CLINLOOP_TEST_POSTGRES_URL")
    if not postgres_url:
        pytest.skip("provide CLINLOOP_TEST_POSTGRES_URL to a dedicated PostgreSQL test database")
    url = make_url(postgres_url)
    assert url.get_driver_name() == "psycopg" and url.get_backend_name() == "postgresql"
    assert url.database and url.database not in {"postgres", "template0", "template1"}

    schema = f"clinloop_test_{uuid4().hex}"
    admin = db.build_engine(url.render_as_string(hide_password=False))
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    isolated = url.update_query_dict({"options": f"-csearch_path={schema}"})
    sandbox_url = isolated.render_as_string(hide_password=False)
    engine = db.build_engine(sandbox_url)
    monkeypatch.setenv("DATABASE_URL", sandbox_url)
    monkeypatch.setenv("DEMO_RUNTIME_ENABLED", "true")
    monkeypatch.setenv("CLINLOOP_DECISION_MODE", "scripted")
    get_settings.cache_clear()
    try:
        command.upgrade(Config("alembic.ini"), "head")
        with db.session_scope(engine) as session:
            for suffix in ("A", "B"):
                PatientRepository(session).ensure(
                    patient_id=f"P-{suffix}",
                    encounter_id=f"ENC-{suffix}",
                    display_name=suffix,
                )
        yield engine
    finally:
        get_settings.cache_clear()
        engine.dispose()
        try:
            with admin.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
        finally:
            admin.dispose()


def _event(event_id: str, *, suffix: str = "A", lab: bool = False) -> ClinicalEvent:
    at = utcnow() - timedelta(minutes=1)
    return ClinicalEvent(
        event_id=event_id,
        patient_id=f"P-{suffix}",
        encounter_id=f"ENC-{suffix}",
        actor=ActorRef(actor_id="LAB-001", role="LABORATORY")
        if lab
        else ActorRef(
            actor_id="DR-001",
            role="PHYSICIAN",
        ),
        event_type=EventType.LAB_RESULT_CREATED if lab else EventType.NOTE_CREATED,
        event_time=at,
        source_time=at,
        payload_ref=f"SRC-{event_id}",
        payload={"item_key": f"SPEC-{suffix}:TEST", "text": "Follow up the synthetic result"},
    )


def _publish(client: TestClient, event: ClinicalEvent, expected_status: int = 202) -> None:
    response = client.post(
        "/api/v1/events",
        json=event.model_dump(mode="json"),
        headers={
            "X-Actor-Id": event.actor.actor_id,
            "X-Actor-Role": event.actor.role,
        },
    )
    assert response.status_code == expected_status, response.text


def test_postgres_ingest_and_two_workers_claim_one_job(postgres_engine: Engine) -> None:
    app = create_app()

    def session_dependency():
        with Session(postgres_engine) as session:
            yield session

    app.dependency_overrides[get_session] = session_dependency
    entered = Event()
    finish = Event()

    def hold(session: Session, event: ClinicalEvent) -> None:
        handle_event(session, event)
        entered.set()
        assert finish.wait(5)

    with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as pool:
        note = _event("NOTE")
        _publish(client, note)
        _publish(client, note, expected_status=409)
        worker = pool.submit(run_pending, postgres_engine, hold)
        try:
            assert entered.wait(5)
            assert pool.submit(run_pending, postgres_engine, handle_event).result(timeout=4) == 0
        finally:
            finish.set()
        assert worker.result(timeout=5) == 1
        _publish(client, _event("RESULT", lab=True))
        assert run_pending(postgres_engine, handle_event) == 1
        assert [item["result_event_id"] for item in client.get("/api/v1/worklist").json()] == [
            "RESULT"
        ]
        assert client.get("/api/v1/events/NOTE/processing").json()["attempts"] == 1


def test_postgres_serializes_one_encounter_but_allows_another(postgres_engine: Engine) -> None:
    with db.session_scope(postgres_engine) as session:
        for event in (_event("01-HELD"), _event("02-SAME"), _event("03-OTHER", suffix="B")):
            ClinicalEventRepository(session).add(event)
            enqueue_event(session, event.event_id)
    entered = Event()
    finish = Event()
    second_name = f"second_{uuid4().hex}"
    second_url = postgres_engine.url.update_query_dict({"application_name": second_name})
    second_engine = db.build_engine(second_url.render_as_string(hide_password=False))

    def hold(session: Session, event: ClinicalEvent) -> None:
        assert event.event_id == "01-HELD"
        entered.set()
        assert finish.wait(10)
        handle_event(session, event)

    def check_second(session: Session, event: ClinicalEvent) -> None:
        assert event.event_id == "02-SAME"
        assert session.get(WorkflowJobRow, "01-HELD").status == "DONE"
        handle_event(session, event)

    try:
        with ThreadPoolExecutor(max_workers=3) as workers:
            first = workers.submit(run_pending, postgres_engine, hold, limit=1)
            try:
                assert entered.wait(5)
                second = workers.submit(run_pending, second_engine, check_second, limit=2)
                deadline = monotonic() + 5
                while monotonic() < deadline:
                    with postgres_engine.connect() as connection:
                        blocked = connection.scalar(
                            text(
                                "SELECT count(*) FROM pg_stat_activity "
                                "WHERE application_name=:name AND wait_event_type='Lock'"
                            ),
                            {"name": second_name},
                        )
                    if blocked:
                        break
                    sleep(0.02)
                else:
                    pytest.fail("second job did not wait for its encounter row lock")
                assert (
                    workers.submit(run_pending, postgres_engine, handle_event).result(timeout=4)
                    == 1
                )
                with db.session_scope(postgres_engine) as session:
                    assert session.get(WorkflowJobRow, "03-OTHER").status == "DONE"
                    assert session.get(WorkflowJobRow, "02-SAME").status == "PENDING"
            finally:
                finish.set()
            assert first.result(timeout=5) == second.result(timeout=5) == 1
    finally:
        second_engine.dispose()


def test_postgres_rolls_back_ingest_and_partial_handler_writes(postgres_engine: Engine) -> None:
    event = _event("NOTE")
    with db.session_scope(postgres_engine) as session:
        ClinicalEventRepository(session).add(event)
        enqueue_event(session, event.event_id)
        session.rollback()
    assert run_pending(postgres_engine, handle_event) == 0
    with db.session_scope(postgres_engine) as session:
        assert ClinicalEventRepository(session).get(event.event_id) is None
        ClinicalEventRepository(session).add(event)
        enqueue_event(session, event.event_id)
        enqueue_event(session, event.event_id)

    def fail(session: Session, _event: ClinicalEvent) -> None:
        PatientRepository(session).ensure(
            patient_id="P-PARTIAL",
            encounter_id="ENC-PARTIAL",
            display_name="Partial",
        )
        raise RuntimeError("Synthetic handler failure")

    assert run_pending(postgres_engine, fail) == 1
    with db.session_scope(postgres_engine) as session:
        assert session.get(Patient, "P-PARTIAL") is None
        job = session.get(WorkflowJobRow, event.event_id)
        assert (job.status, job.attempts, job.last_error) == (
            "PENDING",
            1,
            "EVENT_PROCESSING_FAILED",
        )
    assert run_pending(postgres_engine, handle_event) == 1
