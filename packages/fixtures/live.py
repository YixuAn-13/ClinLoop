"""Synthetic patient registration and event inputs for the live demo."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from apps.api.app.db import build_engine, session_scope
from apps.api.app.repositories import PatientRepository
from packages.contracts import ActorRef, ClinicalEvent, EventType
from packages.fixtures.cases import MAIN_CASE

_PATIENT_A = (MAIN_CASE.patient_id, MAIN_CASE.encounter_id)
_PATIENT_B = ("P-1002", "ENC-2002")
_CULTURE_A = "SPEC-3001:BLOOD_CULTURE"
_CULTURE_B = "SPEC-3002:URINE_CULTURE"
_SUSCEPTIBILITY_A = "SPEC-3001:SUSCEPTIBILITY"
_RESULT_A_ID = "EVT-1002"


def seed_live_cases(session: Session) -> None:
    """Register both demo encounters so the API can accept their first events."""
    patients = PatientRepository(session)
    patients.ensure(
        patient_id=_PATIENT_A[0],
        encounter_id=_PATIENT_A[1],
        display_name=MAIN_CASE.display_name,
        ward=MAIN_CASE.ward,
    )
    patients.ensure(
        patient_id=_PATIENT_B[0],
        encounter_id=_PATIENT_B[1],
        display_name="Synthetic Patient Two",
        ward="SYNTH-WARD-B",
    )


def demo_events(anchor: datetime) -> list[ClinicalEvent]:
    """Build the seven events in publication order within the last 24 hours."""
    if anchor.utcoffset() is None:
        raise ValueError("demo anchor must be timezone-aware")
    anchor_utc = anchor.astimezone(UTC)
    physician = ActorRef(actor_id="DR-001", role="PHYSICIAN", display_name="Dr. Synth (fictional)")
    laboratory = ActorRef(
        actor_id="LAB-001", role="LABORATORY", display_name="Synthetic Lab System"
    )

    def event(
        minutes_before_anchor: int,
        event_id: str,
        event_type: EventType,
        payload_ref: str,
        payload: dict[str, str],
        *,
        scope: tuple[str, str] = _PATIENT_A,
    ) -> ClinicalEvent:
        patient_id, encounter_id = scope
        source_time = anchor_utc - timedelta(minutes=minutes_before_anchor)
        actor = laboratory if event_type is EventType.LAB_RESULT_CREATED else physician
        return ClinicalEvent(
            event_id=event_id,
            patient_id=patient_id,
            encounter_id=encounter_id,
            event_type=event_type,
            event_time=source_time - timedelta(minutes=1),
            source_time=source_time,
            ingested_at=source_time,
            payload_ref=payload_ref,
            actor=actor.model_copy(),
            payload=payload,
        )

    return [
        event(
            650,
            "EVT-1001",
            EventType.NOTE_CREATED,
            "NOTE-5001",
            {
                "text": "今天复查血培养，结果出来后再决定下一步。",
                "item_key": _CULTURE_A,
                "goal": "跟进本次血培养结果",
            },
        ),
        event(
            645,
            "EVT-DEMO-B-NOTE",
            EventType.NOTE_CREATED,
            "NOTE-DEMO-B",
            {
                "text": "本次尿培养已登记，等待结果后继续跟进。",
                "item_key": _CULTURE_B,
                "goal": "跟进本次尿培养结果",
            },
            scope=_PATIENT_B,
        ),
        event(
            360,
            "EVT-DEMO-B-RESULT",
            EventType.LAB_RESULT_CREATED,
            "LAB-DEMO-B",
            {
                "text": "合成尿培养结果已发布。",
                "item_key": _CULTURE_B,
                "specimen_id": "SPEC-3002",
                "panel": "URINE_CULTURE",
            },
            scope=_PATIENT_B,
        ),
        event(
            340,
            "EVT-DEMO-A-OTHER",
            EventType.LAB_RESULT_CREATED,
            "LAB-DEMO-A-OTHER",
            {
                "text": "另一份标本的合成血培养结果已发布。",
                "item_key": "SPEC-3999:BLOOD_CULTURE",
                "specimen_id": "SPEC-3999",
                "panel": "BLOOD_CULTURE",
            },
        ),
        event(
            330,
            _RESULT_A_ID,
            EventType.LAB_RESULT_CREATED,
            "LAB-8821",
            {
                "text": "本次合成血培养结果为阳性。",
                "item_key": _CULTURE_A,
                "specimen_id": "SPEC-3001",
                "panel": "BLOOD_CULTURE",
                "result": "POSITIVE",
            },
        ),
        event(
            120,
            "EVT-1003",
            EventType.PROGRESS_NOTE_CREATED,
            "NOTE-5002",
            {
                "text": "已确认本次血培养结果，继续等待同一标本的药敏结果。",
                "acknowledges_event_id": _RESULT_A_ID,
                "next_item_key": _SUSCEPTIBILITY_A,
                "next_goal": "跟进同一标本的药敏结果",
            },
        ),
        event(
            0,
            "EVT-DEMO-A-SUSCEPTIBILITY",
            EventType.LAB_RESULT_CREATED,
            "LAB-DEMO-A-SUSCEPTIBILITY",
            {
                "text": "同一标本的合成药敏结果已发布。",
                "item_key": _SUSCEPTIBILITY_A,
                "specimen_id": "SPEC-3001",
                "panel": "SUSCEPTIBILITY",
            },
        ),
    ]


def main() -> None:
    """Register the demo encounters on the configured database after migration."""
    engine = build_engine()
    try:
        with session_scope(engine) as session:
            seed_live_cases(session)
    finally:
        engine.dispose()
    print("[seed] registered synthetic encounters P-1001/ENC-2001 and P-1002/ENC-2002")


if __name__ == "__main__":
    main()
