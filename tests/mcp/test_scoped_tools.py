from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session

from apps.api.app.db import build_engine, session_factory
from apps.api.app.repositories import ClinicalEventRepository, PatientRepository
from apps.api.app.settings import get_settings
from apps.api.app.testing import create_schema
from apps.mcp_server.mcp_server.adapters import RepositoryTools
from apps.worker.worker.workflow_tools import workflow_tools
from packages.contracts import ActorRef, ClinicalEvent, EventType
from packages.contracts.runtime import (
    FollowupIntentCandidate,
    InvestigationScope,
    ResultAcknowledgement,
    ToolObservation,
)

AS_OF = datetime(2026, 1, 1, 12, tzinfo=UTC)
BEFORE = AS_OF - timedelta(minutes=1)
AFTER = AS_OF + timedelta(minutes=1)


@pytest.fixture
def scope() -> InvestigationScope:
    return InvestigationScope(
        patient_id="P-A",
        encounter_id="E-A",
        item_key="sample-1",
        as_of=AS_OF.astimezone(timezone(timedelta(hours=8))),
    )


@pytest.fixture
def session() -> Iterator[Session]:
    engine = build_engine("sqlite+pysqlite:///:memory:")
    create_schema(engine)
    with session_factory(engine)() as session:
        patients = PatientRepository(session)
        for patient_id, encounter_id in [("P-A", "E-A"), ("P-A", "E-OLD"), ("P-B", "E-B")]:
            patients.ensure(
                patient_id=patient_id, encounter_id=encounter_id, display_name=patient_id
            )
        session.commit()
        yield session
    engine.dispose()


def test_blank_endpoint_overrides_dotenv_for_in_process_tools(session, monkeypatch, tmp_path):
    (tmp_path / ".env").write_text("CLINLOOP_MCP_ENDPOINT=http://127.0.0.1:8001/mcp\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLINLOOP_MCP_ENDPOINT", " ")
    get_settings.cache_clear()
    try:
        assert isinstance(workflow_tools(session), RepositoryTools)
    finally:
        get_settings.cache_clear()


def add_event(
    session: Session,
    event_id: str,
    *,
    patient_id: str = "P-A",
    encounter_id: str = "E-A",
    event_type: EventType = EventType.LAB_RESULT_CREATED,
    event_time: datetime = BEFORE,
    source_time: datetime = BEFORE,
    received_at: datetime = BEFORE,
    role: str = "LAB_SYSTEM",
    payload: dict | None = None,
) -> None:
    event = ClinicalEvent(
        event_id=event_id,
        patient_id=patient_id,
        encounter_id=encounter_id,
        event_type=event_type,
        event_time=event_time,
        source_time=source_time,
        ingested_at=BEFORE,
        actor=ActorRef(actor_id="actor", role=role),
        payload_ref=event_id,
        payload={"item_key": "sample-1"} if payload is None else payload,
    )
    stored = ClinicalEventRepository(session).add(event)
    # Exercise the database receipt timestamp separately from the inbound DTO timestamp.
    stored.created_at = received_at


def test_scoped_labs_returns_only_visible_matching_patient_encounter_and_item(
    session: Session, scope: InvestigationScope
) -> None:
    add_event(session, "lab-b")
    add_event(session, "lab-a")
    add_event(session, "lab-other-encounter", encounter_id="E-OLD")
    add_event(session, "lab-other-patient", patient_id="P-B", encounter_id="E-B")
    add_event(session, "lab-other-item", payload={"item_key": "sample-2"})
    add_event(session, "lab-without-item", payload={})
    add_event(session, "lab-future-event", event_time=AFTER)
    add_event(session, "lab-future-source", source_time=AFTER)
    add_event(session, "lab-late-ingest", received_at=AFTER)
    add_event(session, "lab-at-cutoff", event_time=AS_OF, source_time=AS_OF, received_at=AS_OF)
    session.commit()

    observed = RepositoryTools(session).get_scoped_labs(scope)

    assert observed.ok
    assert observed.error_code is None
    assert observed.tool_name == "get_scoped_labs"
    assert observed.scope == scope
    assert observed.searched_sources == ["LABS"]
    assert [event.event_id for event in observed.records] == ["lab-a", "lab-b", "lab-at-cutoff"]
    assert observed.records[-1].ingested_at == AS_OF


@pytest.mark.parametrize(
    ("method", "event_type"),
    [
        ("get_scoped_orders", EventType.ORDER_UPDATED),
        ("get_scoped_consults", EventType.CONSULT_NOTE_CREATED),
    ],
)
def test_scoped_orders_and_consults_only_return_visible_matching_records(
    session: Session, scope: InvestigationScope, method: str, event_type: EventType
) -> None:
    add_event(session, "visible", event_type=event_type)
    add_event(session, "other-encounter", event_type=event_type, encounter_id="E-OLD")
    add_event(session, "other-patient", event_type=event_type, patient_id="P-B", encounter_id="E-B")
    add_event(session, "too-late", event_type=event_type, received_at=AFTER)
    add_event(session, "other-item", event_type=event_type, payload={"item_key": "sample-2"})
    session.commit()

    observed = getattr(RepositoryTools(session), method)(scope)
    assert observed.ok
    assert [record.event_id for record in observed.records] == ["visible"]


def test_scoped_notes_requires_an_actual_clinician_response_link(
    session: Session, scope: InvestigationScope
) -> None:
    add_event(session, "lab-visible")
    add_event(session, "lab-other")

    def add_note(event_id: str, *, result_event_id: str = "lab-visible", **kwargs) -> None:
        kwargs.setdefault("role", "PHYSICIAN")
        add_event(
            session,
            event_id,
            event_type=kwargs.pop("event_type", EventType.PROGRESS_NOTE_CREATED),
            payload={"acknowledges_event_id": result_event_id},
            **kwargs,
        )

    add_note("response-physician")
    add_note("response-clinician", role="CLINICIAN")
    add_note("response-later", event_time=AS_OF, source_time=AS_OF, received_at=AS_OF)
    add_note("response-other-result", result_event_id="lab-other")
    add_note("response-other-encounter", encounter_id="E-OLD")
    add_note("response-other-patient", patient_id="P-B", encounter_id="E-B")
    add_note("response-patient", role="PATIENT")
    add_note("response-future-event", event_time=AFTER)
    add_note("response-future-source", source_time=AFTER)
    add_note("response-late-ingest", received_at=AFTER)
    add_note("response-nonprogress-record", event_type=EventType.ORDER_UPDATED)
    session.commit()

    observed = RepositoryTools(session).get_scoped_progress_notes(
        scope, result_event_id="lab-visible"
    )

    assert observed.ok
    assert observed.tool_name == "get_scoped_progress_notes"
    assert observed.searched_sources == ["NOTES"]
    assert [event.event_id for event in observed.records] == [
        "response-clinician",
        "response-physician",
        "response-later",
    ]


def test_scoped_notes_rejects_a_missing_unrelated_or_invisible_target(
    session: Session, scope: InvestigationScope
) -> None:
    add_event(session, "lab-wrong-encounter", encounter_id="E-OLD")
    add_event(session, "lab-wrong-item", payload={"item_key": "sample-2"})
    add_event(session, "lab-late", received_at=AFTER)
    add_event(session, "lab-future-source", source_time=AFTER)
    add_event(session, "lab-future-event", event_time=AFTER)
    add_event(session, "not-a-lab", event_type=EventType.NOTE_CREATED)
    result_event_ids = [
        "lab-missing",
        "lab-wrong-encounter",
        "lab-wrong-item",
        "lab-late",
        "lab-future-source",
        "lab-future-event",
        "not-a-lab",
    ]
    for result_event_id in result_event_ids:
        add_event(
            session,
            f"response-{result_event_id}",
            event_type=EventType.PROGRESS_NOTE_CREATED,
            payload={"acknowledges_event_id": result_event_id},
            role="PHYSICIAN",
        )
    session.commit()

    tools = RepositoryTools(session)
    for result_event_id in result_event_ids:
        observed = tools.get_scoped_progress_notes(scope, result_event_id=result_event_id)
        assert not observed.ok, result_event_id
        assert observed.error_code == "RESULT_NOT_VISIBLE"
        assert observed.records == observed.searched_sources == []


def test_successful_empty_search_is_distinct_from_unknown_scope(
    session: Session, scope: InvestigationScope
) -> None:
    tools = RepositoryTools(session)
    no_matching_labs = tools.get_scoped_labs(scope)
    assert no_matching_labs.ok
    assert no_matching_labs.records == []
    assert no_matching_labs.searched_sources == ["LABS"]

    add_event(session, "lab-visible")
    session.commit()
    no_matching_notes = tools.get_scoped_progress_notes(scope, result_event_id="lab-visible")
    assert no_matching_notes.ok
    assert no_matching_notes.records == []
    assert no_matching_notes.searched_sources == ["NOTES"]

    for encounter_id in ("E-MISSING", "E-B"):
        invalid_scope = scope.model_copy(update={"encounter_id": encounter_id})
        for observation in (
            tools.get_scoped_labs(invalid_scope),
            tools.get_scoped_progress_notes(invalid_scope, result_event_id="lab-visible"),
        ):
            assert not observation.ok
            assert observation.error_code == "UNKNOWN_SCOPE"
            assert observation.records == observation.searched_sources == []


def test_database_error_does_not_return_successful_empty_search(scope: InvestigationScope) -> None:
    engine = build_engine("sqlite+pysqlite:///:memory:")
    try:
        with session_factory(engine)() as session:
            observed = RepositoryTools(session).get_scoped_labs(scope)
    finally:
        engine.dispose()

    assert not observed.ok
    assert observed.error_code == "QUERY_FAILED"
    assert observed.records == observed.searched_sources == []


def test_scope_requires_timezone_and_observation_requires_consistent_status(
    scope: InvestigationScope,
) -> None:
    with pytest.raises(ValidationError):
        InvestigationScope(**{**scope.model_dump(), "as_of": AS_OF.replace(tzinfo=None)})
    with pytest.raises(ValidationError):
        ToolObservation(tool_name="get_scoped_labs", scope=scope, ok=False)
    with pytest.raises(ValidationError):
        ToolObservation(
            tool_name="get_scoped_labs", scope=scope, ok=True, error_code="QUERY_FAILED"
        )


def test_followup_contracts_require_valid_item_keys_and_result_references() -> None:
    candidate = FollowupIntentCandidate(item_key=" sample-1 ", goal="Review the result")
    acknowledgement = ResultAcknowledgement(acknowledges_event_id="lab-visible")
    assert candidate.item_key == "sample-1"
    assert acknowledgement.next_item_key is None
    assert acknowledgement.next_goal is None

    with pytest.raises(ValidationError):
        FollowupIntentCandidate(item_key=" ", goal="Review the result")
    with pytest.raises(ValidationError):
        FollowupIntentCandidate(item_key="x" * 129, goal="Review the result")
    with pytest.raises(ValidationError):
        ResultAcknowledgement(acknowledges_event_id="x" * 65)
