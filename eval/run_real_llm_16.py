"""Run the frozen 16-case x 5-group real LLM comparison and ablation study (V2.0 X2).

Reads all endpoints and API keys exclusively from environment variables:
  CLINLOOP_MODEL_ENDPOINT, CLINLOOP_MODEL_NAME, CLINLOOP_MODEL_API_KEY
  CLINLOOP_EVAL_ENDPOINT, CLINLOOP_EVAL_MODEL, CLINLOOP_EVAL_API_KEY

Captures per-case provider errors honestly without hiding failures or substituting mocks.
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path
from typing import Any

from apps.api.app.settings import Settings
from apps.worker.worker.providers import build_decision_provider
from eval.baselines import make_handler
from eval.baselines.durable import DurableClinLoopAdapter
from eval.baselines.providers import ModelProviderError, real_http_provider
from eval.config import ExperimentConfig
from eval.freeze_dataset import load_manifest, write_json
from eval.metrics.definitions import compute_metrics
from eval.models import CasePrediction, HandoffPrediction, ReplayResult
from eval.replay.replayer import canonicalize, replay


def _empty_result(case, error_code: str) -> ReplayResult:
    as_of = max(max(e.event_time, e.source_time) for e in case.events)
    return ReplayResult(
        patient_id=case.patient_id,
        event_ids=[e.event_id for e in case.events],
        runs=[],
        tool_calls=[],
        prediction=CasePrediction(
            patient_id=case.patient_id,
            findings=[],
            handoff=HandoffPrediction(
                patient_id=case.patient_id,
                item_ids=[],
                evidence_ids=[],
                generated_at=as_of,
            ),
        ),
        model_calls=[{"status": "FAILED", "error_code": error_code}],
        final_states={"jobs": [{"status": "FAILED", "error_code": error_code}]},
    )


def _eval_group(
    cases,
    *,
    key: str,
    label: str,
    description: str,
    handler_factory,
    delay_seconds: float,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    results: list[ReplayResult] = []
    failures: list[dict[str, Any]] = []
    total_latency_ms = 0
    latency_samples = 0
    total_input_tokens = 0
    total_output_tokens = 0

    for idx, case in enumerate(cases):
        if idx > 0 and delay_seconds > 0:
            time.sleep(delay_seconds)
        started = time.monotonic()
        last_err: tuple[str, Exception] | None = None
        res: ReplayResult | None = None
        for attempt in range(2):
            try:
                candidate = replay(case, handler_factory())
                failed_http = [
                    job
                    for job in candidate.final_states.get("jobs", [])
                    if job.get("status") == "FAILED" and job.get("error_code") == "MODEL_HTTP_ERROR"
                ]
                if failed_http and attempt == 0:
                    print(f"  [{key}] {case.case_id} rate-limited, backing off 15s...", flush=True)
                    time.sleep(15.0)
                    continue
                res = candidate
                last_err = None
                break
            except ModelProviderError as exc:
                code = str(exc) or "MODEL_PROVIDER_ERROR"
                if code == "MODEL_HTTP_ERROR" and attempt == 0:
                    print(f"  [{key}] {case.case_id} HTTP error, backing off 15s...", flush=True)
                    time.sleep(15.0)
                    continue
                last_err = (code, exc)
                break
            except Exception as exc:
                last_err = (type(exc).__name__, exc)
                break

        if res is not None:
            elapsed_ms = round((time.monotonic() - started) * 1000)
            results.append(res)
            failed_jobs = [
                job for job in res.final_states.get("jobs", []) if job.get("status") == "FAILED"
            ]
            if failed_jobs:
                failures.append(
                    {
                        "group": key,
                        "case_id": case.case_id,
                        "defect": case.annotation.defect_type.value
                        if case.annotation.defect_type
                        else "normal",
                        "error_code": failed_jobs[0].get("error_code", "JOB_FAILED"),
                    }
                )
            for call in res.model_calls:
                if isinstance(call.get("elapsed_ms"), int):
                    total_latency_ms += call["elapsed_ms"]
                    latency_samples += 1
                if isinstance(call.get("input_tokens"), int):
                    total_input_tokens += call["input_tokens"]
                if isinstance(call.get("output_tokens"), int):
                    total_output_tokens += call["output_tokens"]
            if not res.model_calls:
                total_latency_ms += elapsed_ms
                latency_samples += 1
        else:
            assert last_err is not None
            code = last_err[0]
            results.append(_empty_result(case, code))
            failures.append(
                {
                    "group": key,
                    "case_id": case.case_id,
                    "defect": case.annotation.defect_type.value
                    if case.annotation.defect_type
                    else "normal",
                    "error_code": code,
                }
            )
        print(f"  [{key}] {idx + 1}/{len(cases)} {case.case_id} done", flush=True)

    metrics = compute_metrics(cases, results)
    tool_calls = sum(len(r.tool_calls) for r in results)
    model_calls = sum(len(r.model_calls) for r in results)
    failed_jobs = len(failures)
    row = {
        "key": key,
        "label": label,
        "description": description,
        "provider_kind": "real_http",
        "gap_recall": round(float(metrics.gap_recall), 4),
        "gap_precision": round(float(metrics.gap_precision), 4),
        "gap_f1": round(float(metrics.gap_f1), 4),
        "false_alarm_rate": round(float(metrics.false_alarm_rate), 4),
        "evidence_coverage": round(float(metrics.evidence_coverage), 4),
        "handoff_omission_rate": round(float(metrics.handoff_omission_rate), 4),
        "true_positives": int(metrics.true_positives),
        "gaps": int(metrics.gaps),
        "false_alarms": int(metrics.false_alarms),
        "normal_opportunities": int(metrics.normal_opportunities),
        "tool_calls": int(tool_calls),
        "avg_tool_calls_per_case": round(tool_calls / len(cases), 2),
        "waiting_runs": 0,
        "resumed_waits": 0,
        "model_calls": int(model_calls),
        "failed_jobs": int(failed_jobs),
        "avg_latency_ms": round(total_latency_ms / latency_samples) if latency_samples else None,
        "total_input_tokens": int(total_input_tokens),
        "total_output_tokens": int(total_output_tokens),
    }
    raw_replays = [canonicalize(r) for r in results]
    return {"row": row, "failures": failures, "replays": raw_replays}, failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the frozen 16-case x 5-group real LLM comparison and ablation."
    )
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--delay", type=float, default=1.2)
    args = parser.parse_args(argv)

    manifest = load_manifest(args.manifest)
    cases = manifest.cases
    eval_provider = real_http_provider()
    worker_provider = build_decision_provider(Settings(clinloop_decision_mode="http"))
    assert worker_provider is not None

    specs = [
        (
            "direct_llm",
            "Direct LLM（单次全量直出）",
            "直接将可见临床事件输入模型一次性预测缺口与交接，无持久化状态与工具取证。",
            lambda: make_handler("direct_llm", eval_provider),
        ),
        (
            "rag_template",
            "RAG + Template（检索模板基线）",
            "按检索模板筛选相关片段后交由单次模型输出预测。",
            lambda: make_handler("rag_template", eval_provider),
        ),
        (
            "clinloop_http_fixed",
            "ClinLoop（真实模型 + 固定工具）",
            "真实模型在 4 选项（含 3 干扰项）中识别查房意图，后台固定 2 步只读取证与守卫提交。",
            lambda: DurableClinLoopAdapter(
                ExperimentConfig(agent_provider="http", trigger_mode="event", tool_policy="fixed"),
                model_provider=worker_provider,
            ),
        ),
        (
            "clinloop_http_dynamic",
            "ClinLoop（真实模型 + 动态多步 Agent）",
            "真实模型 4 选项查房意图识别 + X1 动态多步只读取证（未确认自动追查医嘱链）。",
            lambda: DurableClinLoopAdapter(
                ExperimentConfig(
                    agent_provider="http", trigger_mode="event", tool_policy="dynamic"
                ),
                model_provider=worker_provider,
            ),
        ),
        (
            "clinloop_http_no_memory",
            "消融：ClinLoop（真实模型 + 去记忆）",
            "相同真实模型识别查房意图，但清空跨事件 OpenLoop / Wait 持久化记忆。",
            lambda: DurableClinLoopAdapter(
                ExperimentConfig(
                    agent_provider="http",
                    trigger_mode="event",
                    memory_enabled=False,
                    tool_policy="fixed",
                ),
                model_provider=worker_provider,
            ),
        ),
    ]

    args.output_dir.mkdir(parents=True, exist_ok=True)
    group_rows: list[dict[str, Any]] = []
    all_failures: list[dict[str, Any]] = []

    for key, label, desc, factory in specs:
        print(
            f"\n=== Running {key} ({len(cases)} cases, model={eval_provider.name}) ===", flush=True
        )
        payload, failures = _eval_group(
            cases,
            key=key,
            label=label,
            description=desc,
            handler_factory=factory,
            delay_seconds=args.delay,
        )
        write_json(args.output_dir / f"report-16-{key}.json", payload)
        group_rows.append(payload["row"])
        all_failures.extend(failures)

    summary = {
        "status": "completed",
        "case_count": len(cases),
        "dataset_sha256": manifest.dataset_sha256,
        "options_per_case": 4,
        "distractors_per_case": 3,
        "model_name": eval_provider.name,
        "note": (
            f"在冻结 16 例分层集（4 正常 + 4 类缺口各 3 例，每例 1 目标 + 3 干扰项）上实跑 "
            f"{eval_provider.name} 完整 5 组对照与消融，所有失败样本如实计入统计。"
        ),
        "planned_groups": [row["label"] for row in group_rows],
        "groups": group_rows,
        "failures": all_failures,
    }
    write_json(args.output_dir / "real-llm-16-summary.json", summary)
    print(
        f"\nSaved real-llm-16-summary.json ({len(all_failures)} total case failures).", flush=True
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
