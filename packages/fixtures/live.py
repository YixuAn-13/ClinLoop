"""Synthetic patient registration and event inputs for the live demo."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from apps.api.app.db import build_engine, session_scope
from apps.api.app.db_models import Encounter
from apps.api.app.repositories import PatientRepository
from packages.contracts import ActorRef, ClinicalEvent, EventType
from packages.fixtures.cases import MAIN_CASE

_PATIENT_A = (MAIN_CASE.patient_id, MAIN_CASE.encounter_id)
_PATIENT_B = ("P-1002", "ENC-2002")
_CULTURE_A = "SPEC-3001:BLOOD_CULTURE"
_CULTURE_B = "SPEC-3002:URINE_CULTURE"
_SUSCEPTIBILITY_A = "SPEC-3001:SUSCEPTIBILITY"
_RESULT_A_ID = "EVT-1002"
_FOLLOWUP_OPTIONS = {
    _PATIENT_A[1]: (
        (_CULTURE_A, "复查血培养"),
        ("SPEC-3101:URINE_CULTURE", "复查尿培养"),
    ),
    _PATIENT_B[1]: (
        (_CULTURE_B, "本次尿培养"),
        ("SPEC-3102:BLOOD_CULTURE", "本次血培养"),
    ),
}


def _options(encounter_id: str) -> list[dict[str, str]]:
    return [
        {"item_key": item_key, "label": label}
        for item_key, label in _FOLLOWUP_OPTIONS[encounter_id]
    ]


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
    for encounter_id in _FOLLOWUP_OPTIONS:
        encounter = session.get(Encounter, encounter_id)
        assert encounter is not None
        encounter.payload = {**encounter.payload, "followup_options": _options(encounter_id)}


def demo_events(anchor: datetime, *, model: bool = False) -> list[ClinicalEvent]:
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
        payload: dict[str, Any],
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

    events = [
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
    if model:
        for record in events[:2]:
            record.payload = {
                "text": record.payload["text"],
                "followup_options": _options(record.encounter_id),
            }
    return events


def demo_order_events(plan: ClinicalEvent) -> list[ClinicalEvent]:
    """Prepare observable order and specimen-collection records after a plan."""
    if plan.event_type is not EventType.NOTE_CREATED:
        raise ValueError("expected a plan event")
    options = _FOLLOWUP_OPTIONS[plan.encounter_id]
    item_key, label = options[0]
    return [
        ClinicalEvent(
            event_id=f"{plan.event_id}-{stage}",
            event_type=EventType.ORDER_UPDATED,
            patient_id=plan.patient_id,
            encounter_id=plan.encounter_id,
            event_time=plan.event_time + timedelta(minutes=minutes),
            source_time=plan.source_time + timedelta(minutes=minutes),
            payload_ref=f"ORDER-{plan.encounter_id}-{stage}",
            actor=plan.actor,
            payload={"item_key": item_key, "stage": stage, "text": f"{label}：{description}"},
        )
        for stage, minutes, description in (
            ("ORDER", 10, "医嘱已登记"),
            ("EXECUTION", 30, "已采集标本"),
        )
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
