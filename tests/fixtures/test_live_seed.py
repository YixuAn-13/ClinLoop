from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from apps.api.app.db import Base, build_engine, create_schema, session_scope
from apps.api.app.db_models import Encounter, Patient
from packages.contracts import EventType
from packages.fixtures.live import demo_events, seed_live_cases


def test_live_seed_creates_only_two_synthetic_encounters(tmp_path: Path) -> None:
    path = tmp_path / "live.sqlite3"
    engine = build_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    try:
        create_schema(engine)
        for _ in range(2):
            with session_scope(engine) as session:
                seed_live_cases(session)

            with session_scope(engine) as session:
                patients = session.execute(
                    select(Patient.patient_id, Patient.synthetic).order_by(Patient.patient_id)
                ).all()
                assert patients == [("P-1001", True), ("P-1002", True)]
                encounters = session.execute(
                    select(Encounter.encounter_id, Encounter.patient_id).order_by(
                        Encounter.encounter_id
                    )
                ).all()
                assert encounters == [("ENC-2001", "P-1001"), ("ENC-2002", "P-1002")]
                for name, table in Base.metadata.tables.items():
                    if name not in {"patients", "encounters"}:
                        assert session.scalar(select(func.count()).select_from(table)) == 0, name
    finally:
        engine.dispose()


def test_demo_events_include_interleaved_results_and_an_explicit_clinician_response() -> None:
    events = demo_events(datetime(2026, 11, 27, 12, tzinfo=UTC))
    assert len({event.event_id for event in events}) == len(events) == 7
    assert len({event.payload_ref for event in events}) == 7
    assert [(event.event_type, event.patient_id, event.encounter_id) for event in events] == [
        (EventType.NOTE_CREATED, "P-1001", "ENC-2001"),
        (EventType.NOTE_CREATED, "P-1002", "ENC-2002"),
        (EventType.LAB_RESULT_CREATED, "P-1002", "ENC-2002"),
        (EventType.LAB_RESULT_CREATED, "P-1001", "ENC-2001"),
        (EventType.LAB_RESULT_CREATED, "P-1001", "ENC-2001"),
        (EventType.PROGRESS_NOTE_CREATED, "P-1001", "ENC-2001"),
        (EventType.LAB_RESULT_CREATED, "P-1001", "ENC-2001"),
    ]
    note_a, note_b, result_b, unrelated_a, result_a, progress_a, susceptibility_a = events
    assert note_a.payload["item_key"] == result_a.payload["item_key"] == "SPEC-3001:BLOOD_CULTURE"
    assert note_b.payload["item_key"] == result_b.payload["item_key"] == "SPEC-3002:URINE_CULTURE"
    assert unrelated_a.payload["item_key"] == "SPEC-3999:BLOOD_CULTURE"
    assert progress_a.payload["acknowledges_event_id"] == result_a.event_id
    assert (
        progress_a.payload["next_item_key"]
        == susceptibility_a.payload["item_key"]
        == "SPEC-3001:SUSCEPTIBILITY"
    )
    assert all(event.payload["text"] for event in events)
    for event in (note_a, note_b, progress_a):
        assert (event.actor.actor_id, event.actor.role) == ("DR-001", "PHYSICIAN")
    for event in (result_a, result_b, unrelated_a, susceptibility_a):
        assert (event.actor.actor_id, event.actor.role) == ("LAB-001", "LABORATORY")


def test_demo_events_use_a_repeatable_timeline_in_the_last_day() -> None:
    anchor = datetime(2026, 11, 27, 12, tzinfo=UTC)
    events = demo_events(anchor)
    assert demo_events(anchor) == events
    assert all(
        anchor - timedelta(days=1) < event.event_time <= event.source_time <= anchor
        for event in events
    )
    assert all(
        earlier.event_time < later.event_time and earlier.source_time < later.source_time
        for earlier, later in zip(events[:-1], events[1:], strict=True)
    )
    shift = timedelta(days=1)
    later_events = demo_events(anchor + shift)
    assert [
        (event.event_id, event.event_time + shift, event.source_time + shift) for event in events
    ] == [(event.event_id, event.event_time, event.source_time) for event in later_events]


def test_demo_event_stays_before_anchor_across_a_clock_change() -> None:
    anchor = datetime(2026, 3, 8, 3, tzinfo=ZoneInfo("America/New_York"))
    last_event = demo_events(anchor)[-1]
    assert last_event.event_time.astimezone(UTC) == datetime(2026, 3, 8, 6, 59, tzinfo=UTC)
    assert last_event.source_time.astimezone(UTC) == datetime(2026, 3, 8, 7, tzinfo=UTC)
