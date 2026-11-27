from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from threading import Barrier

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, inspect, text
from sqlalchemy.orm import Session

from apps.api.app.db import build_engine, session_scope
from apps.api.app.repositories import ClinicalEventRepository, LoopRepository, PatientRepository
from apps.api.app.testing import create_schema
from packages.contracts import ActorRef, ClinicalEvent, EventType, OpenLoop


@pytest.fixture
def engine(tmp_path) -> Iterator[Engine]:
    engine = build_engine(f"sqlite+pysqlite:///{(tmp_path / 'demo.sqlite3').as_posix()}")
    create_schema(engine)
    try:
        yield engine
    finally:
        engine.dispose()


def record() -> ClinicalEvent:
    now = datetime(2026, 6, 3, 10, tzinfo=UTC)
    return ClinicalEvent(
        event_id="EVT-A",
        patient_id="P-A",
        encounter_id="ENC-A",
        event_type=EventType.NOTE_CREATED,
        event_time=now,
        source_time=now,
        payload_ref="NOTE-A",
        actor=ActorRef(actor_id="DR-A", role="PHYSICIAN"),
        payload={"text": "原始临床事件", "item_key": "SAMPLE-A:CULTURE"},
    )


def save_event_and_job(session: Session, event: ClinicalEvent) -> None:
    from apps.worker.worker.jobs import enqueue_event

    ClinicalEventRepository(session).add(event)
    enqueue_event(session, event.event_id)


def save_patient(session: Session, event: ClinicalEvent) -> None:
    PatientRepository(session).ensure(
        patient_id=event.patient_id,
        encounter_id=event.encounter_id,
        display_name=event.payload["text"],
    )


def test_process_committed_event_on_reopened_database(engine: Engine) -> None:
    from apps.api.app.db_models import WorkflowJobRow
    from apps.worker.worker.jobs import enqueue_event, run_pending

    event = record()
    with session_scope(engine) as session:
        save_event_and_job(session, event)

    reopened = build_engine(str(engine.url))
    try:

        def handle(session: Session, stored_event: ClinicalEvent) -> None:
            assert stored_event.model_dump(exclude={"ingested_at"}) == event.model_dump(
                exclude={"ingested_at"}
            )
            save_patient(session, stored_event)

        assert run_pending(reopened, handle) == 1
        with session_scope(reopened) as session:
            enqueue_event(session, event.event_id)
        assert run_pending(reopened, handle) == 0

        with session_scope(reopened) as session:
            job = session.get(WorkflowJobRow, event.event_id)
            assert (job.status, job.attempts, job.last_error) == ("DONE", 1, None)
            assert session.execute(text("SELECT display_name FROM patients")).scalar_one() == (
                "原始临床事件"
            )
    finally:
        reopened.dispose()


def test_rolling_back_ingest_discards_both_event_and_job(engine: Engine) -> None:
    from apps.worker.worker.jobs import run_pending

    event = record()
    with session_scope(engine) as session:
        save_event_and_job(session, event)
        session.rollback()

    assert run_pending(engine, save_patient) == 0
    with session_scope(engine) as session:
        assert ClinicalEventRepository(session).get(event.event_id) is None


def test_handler_failure_rolls_back_writes_and_retries_the_next_poll(engine: Engine) -> None:
    from apps.api.app.db_models import Patient, WorkflowJobRow
    from apps.worker.worker.jobs import run_pending

    event = record()
    with session_scope(engine) as session:
        save_event_and_job(session, event)

    def fail(session: Session, stored_event: ClinicalEvent) -> None:
        save_patient(session, stored_event)
        session.flush()
        raise ValueError(f"Private payload: {stored_event.payload!r}")

    assert run_pending(engine, fail) == 1
    with session_scope(engine) as session:
        job = session.get(WorkflowJobRow, event.event_id)
        assert (job.status, job.attempts) == ("PENDING", 1)
        assert job.last_error == "EVENT_PROCESSING_FAILED"
        assert session.get(Patient, event.patient_id) is None

    assert run_pending(engine, save_patient) == 1
    with session_scope(engine) as session:
        job = session.get(WorkflowJobRow, event.event_id)
        assert (job.status, job.attempts, job.last_error) == ("DONE", 2, None)
        assert session.get(Patient, event.patient_id) is not None


def test_job_stops_after_three_failed_attempts(engine: Engine) -> None:
    from apps.api.app.db_models import WorkflowJobRow
    from apps.worker.worker.jobs import run_pending

    event = record()
    with session_scope(engine) as session:
        save_event_and_job(session, event)

    def fail(session: Session, stored_event: ClinicalEvent) -> None:
        raise RuntimeError(stored_event.payload["text"])

    assert [run_pending(engine, fail) for _ in range(4)] == [1, 1, 1, 0]
    with session_scope(engine) as session:
        job = session.get(WorkflowJobRow, event.event_id)
        assert (job.status, job.attempts, job.last_error) == (
            "FAILED",
            3,
            "EVENT_PROCESSING_FAILED",
        )


def test_interrupted_worker_leaves_job_pending_for_restart(engine: Engine) -> None:
    from apps.api.app.db_models import Patient, WorkflowJobRow
    from apps.worker.worker.jobs import run_pending

    event = record()
    with session_scope(engine) as session:
        save_event_and_job(session, event)

    def interrupt(session: Session, stored_event: ClinicalEvent) -> None:
        save_patient(session, stored_event)
        session.flush()
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_pending(engine, interrupt)
    with session_scope(engine) as session:
        job = session.get(WorkflowJobRow, event.event_id)
        assert (job.status, job.attempts) == ("PENDING", 0)
        assert session.get(Patient, event.patient_id) is None

    assert run_pending(engine, save_patient) == 1


def test_concurrent_worker_polls_share_one_job_attempt(engine: Engine) -> None:
    from apps.api.app.db_models import WorkflowJobRow
    from apps.worker.worker.jobs import run_pending

    event = record()
    with session_scope(engine) as session:
        save_event_and_job(session, event)

    workers_ready = Barrier(2)

    def poll() -> int:
        worker_engine = build_engine(str(engine.url))
        try:
            workers_ready.wait(timeout=5)
            return run_pending(worker_engine, save_patient)
        finally:
            worker_engine.dispose()

    with ThreadPoolExecutor(max_workers=2) as executor:
        attempts = list(executor.map(lambda _: poll(), range(2)))
    assert sorted(attempts) == [0, 1]
    with session_scope(engine) as session:
        job = session.get(WorkflowJobRow, event.event_id)
        assert (job.status, job.attempts) == ("DONE", 1)


def test_workflow_wait_returns_utc_on_sqlite(engine: Engine) -> None:
    from apps.api.app.db_models import WorkflowWaitRow

    event = record()
    planned_at = datetime(2026, 6, 3, 18, tzinfo=timezone(timedelta(hours=8)))
    with session_scope(engine) as session:
        LoopRepository(session).add(
            OpenLoop(
                loop_id="LOOP-A",
                patient_id=event.patient_id,
                encounter_id=event.encounter_id,
                intent_id="INTENT-A",
                goal="复查",
            )
        )
        session.add(
            WorkflowWaitRow(loop_id="LOOP-A", item_key="SAMPLE-A:CULTURE", not_before=planned_at)
        )

    with session_scope(engine) as session:
        wait = session.get(WorkflowWaitRow, "LOOP-A")
        assert wait.not_before.isoformat() == "2026-06-03T10:00:00+00:00"
        assert wait.ready_at is None


def test_migration_adds_demo_tables_to_existing_sqlite_database(tmp_path, monkeypatch) -> None:
    database_url = f"sqlite+pysqlite:///{(tmp_path / 'upgrade.sqlite3').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    config = Config("alembic.ini")
    command.upgrade(config, "0001")
    event = record()
    migrated = build_engine(database_url)
    try:
        with session_scope(migrated) as session:
            ClinicalEventRepository(session).add(event)
            stored_event = ClinicalEventRepository(session).get(event.event_id)
        command.upgrade(config, "head")
        assert {"workflow_jobs", "workflow_waits"} <= set(inspect(migrated).get_table_names())
        with session_scope(migrated) as session:
            assert ClinicalEventRepository(session).get(event.event_id) == stored_event
        command.downgrade(config, "0001")
        assert {"workflow_jobs", "workflow_waits"}.isdisjoint(inspect(migrated).get_table_names())
        with session_scope(migrated) as session:
            assert ClinicalEventRepository(session).get(event.event_id) == stored_event
    finally:
        migrated.dispose()


@pytest.mark.parametrize(
    ("enabled", "url", "message"),
    [
        ("false", "sqlite:///test.sqlite3", "Set DEMO_RUNTIME_ENABLED=true"),
        ("true", "postgresql://db/clinloop", "Set DATABASE_URL to the same SQLite file"),
        ("true", "sqlite:///:memory:", "Set DATABASE_URL to the same SQLite file"),
        ("true", "broken", "Set DATABASE_URL to the same SQLite file"),
    ],
)
def test_worker_cli_reports_invalid_startup_configuration(
    monkeypatch, capsys, enabled: str, url: str, message: str
) -> None:
    from apps.worker.worker.__main__ import main

    monkeypatch.setenv("DEMO_RUNTIME_ENABLED", enabled)
    monkeypatch.setenv("DATABASE_URL", url)
    with pytest.raises(SystemExit) as failure:
        main(["--once"])
    assert failure.value.code == 2
    assert message in capsys.readouterr().err
