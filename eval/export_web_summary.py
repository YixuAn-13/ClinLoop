"""Export frozen V2.0 evaluation and ablation reports into a clean web JSON summary."""

from __future__ import annotations

import argparse
import json
from hashlib import sha256
from pathlib import Path
from typing import Any

from eval.freeze_dataset import load_manifest, write_json
from eval.models import SyntheticCase
from eval.replay.replayer import canonicalize


def select_stratified_16(cases: list[SyntheticCase]) -> list[SyntheticCase]:
    """Select the canonical 16-case subset: 4 normal + 3 per each of the 4 defect types."""
    quotas = {
        "normal": 4,
        "PLAN_WITHOUT_ORDER": 3,
        "ORDER_WITHOUT_EXECUTION": 3,
        "RESULT_WITHOUT_ACKNOWLEDGEMENT": 3,
        "LOOP_MISSING_FROM_HANDOFF": 3,
    }
    picked: list[SyntheticCase] = []
    counts = dict.fromkeys(quotas, 0)
    for case in cases:
        label = case.annotation.defect_type.value if case.annotation.defect_type else "normal"
        if counts[label] < quotas[label]:
            picked.append(case)
            counts[label] += 1
        if len(picked) == 16:
            break
    if len(picked) != 16:
        raise ValueError(f"Expected 16 stratified cases, only found {len(picked)}: {counts}")
    return picked


def _extract_method_row(
    label: str,
    group_key: str,
    method_payload: dict[str, Any],
    *,
    case_count: int,
    description: str,
) -> dict[str, Any]:
    metrics = method_payload["metrics"]
    tool_calls = method_payload.get("tool_calls", 0)
    return {
        "key": group_key,
        "label": label,
        "description": description,
        "provider_kind": method_payload.get("provider_kind", "unknown"),
        "gap_recall": round(float(metrics["gap_recall"]), 4),
        "gap_precision": round(float(metrics["gap_precision"]), 4),
        "gap_f1": round(float(metrics["gap_f1"]), 4),
        "false_alarm_rate": round(float(metrics["false_alarm_rate"]), 4),
        "evidence_coverage": round(float(metrics["evidence_coverage"]), 4),
        "handoff_omission_rate": round(float(metrics["handoff_omission_rate"]), 4),
        "true_positives": int(metrics["true_positives"]),
        "gaps": int(metrics["gaps"]),
        "false_alarms": int(metrics["false_alarms"]),
        "normal_opportunities": int(metrics["normal_opportunities"]),
        "tool_calls": int(tool_calls),
        "avg_tool_calls_per_case": round(tool_calls / case_count, 2) if case_count else 0.0,
        "waiting_runs": int(method_payload.get("waiting_runs", 0)),
        "resumed_waits": int(method_payload.get("resumed_waits", 0)),
        "model_calls": int(method_payload.get("model_calls", 0)),
        "failed_jobs": int(method_payload.get("failed_jobs", 0)),
    }


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def build_web_summary(input_dir: Path) -> dict[str, Any]:
    """Aggregate frozen 100-case and optional 16-case LLM reports for the showcase UI."""
    manifest_100 = load_manifest(input_dir / "manifest-100.json")
    report_event_fixed = _load_json(input_dir / "report-100-event-fixed.json")
    report_event_dynamic = _load_json(input_dir / "report-100-event-dynamic.json")
    report_handoff = _load_json(input_dir / "report-100-handoff-only.json")
    report_no_memory = _load_json(input_dir / "report-100-no-memory.json")

    case_count = int(report_event_fixed["case_count"])
    layer1_groups = [
        _extract_method_row(
            "Rule Engine（纯规则基线）",
            "rule_engine",
            report_event_fixed["methods"]["rule_engine"],
            case_count=case_count,
            description="固定状态规则扫描，无持久化待办追踪与动态取证轨迹。",
        ),
        _extract_method_row(
            "ClinLoop（事件驱动 · 固定工具）",
            "clinloop_event_fixed",
            report_event_fixed["methods"]["ClinLoop"],
            case_count=case_count,
            description="完整跨事件持久化记忆，结果到达固定 2 步只读取证。",
        ),
        _extract_method_row(
            "ClinLoop（事件驱动 · 动态多步 Agent）",
            "clinloop_event_dynamic",
            report_event_dynamic["methods"]["ClinLoop"],
            case_count=case_count,
            description="启用 X1 动态调查器：已确认 2 步提前停止，未确认 3 步追查医嘱链。",
        ),
        _extract_method_row(
            "消融：仅交接触发（Handoff-Only）",
            "ablation_handoff_only",
            report_handoff["methods"]["ClinLoop"],
            case_count=case_count,
            description="关闭实时事件唤醒，仅在交班节点集中处理，丧失异步过程响应与中间恢复。",
        ),
        _extract_method_row(
            "消融：去结构化记忆（No-Memory）",
            "ablation_no_memory",
            report_no_memory["methods"]["ClinLoop"],
            case_count=case_count,
            description="清空跨事件 OpenLoop / Wait 持久化记忆，模拟无长程状态跟踪的退化行为。",
        ),
    ]

    llm_summary_file = input_dir / "real-llm-16-summary.json"
    if llm_summary_file.is_file():
        layer2 = _load_json(llm_summary_file)
    else:
        layer2 = {
            "status": "pending_api_run",
            "case_count": 16,
            "options_per_case": 4,
            "distractors_per_case": 3,
            "model_name": None,
            "note": (
                "16 例真实 LLM 五组对照与消融代码与分层数据集已冻结就绪；"
                "配置 CLINLOOP_MODEL_* / CLINLOOP_EVAL_* 环境变量后即可一键补跑，绝不以 mock 数据充数。"
            ),
            "planned_groups": [
                "Direct LLM",
                "RAG + Template",
                "ClinLoop (fixed)",
                "ClinLoop (dynamic)",
                "ClinLoop (no-memory)",
            ],
            "groups": [],
        }

    return {
        "schema_version": "2.0",
        "synthetic_only": True,
        "disclaimer": (
            "所有指标均在受控合成病例语料上实测，用于验证任务跟踪、记忆恢复与证据绑定机制，"
            "不构成真实医院临床有效性证明。"
        ),
        "dataset": {
            "seed": manifest_100.seed,
            "case_count": manifest_100.case_count,
            "dataset_sha256": manifest_100.dataset_sha256,
            "distribution": report_event_fixed["distribution"],
        },
        "layer1_full_corpus": {
            "status": "completed",
            "case_count": case_count,
            "groups": layer1_groups,
        },
        "layer2_real_llm_16": layer2,
        "dynamic_paths_showcase": [
            {
                "id": "path_b_confirmed",
                "title": "路径 B：正常已确认病例（2 步提前停止，零误报）",
                "trigger": "独立正常合成病例：检验结果到达时可见范围内已有医生确认病程记录",
                "outcome": "CONFIRMED",
                "steps": [
                    {
                        "step": 1,
                        "kind": "ACT",
                        "tool": "get_scoped_labs",
                        "reason": "核对作用域内的匹配检验结果记录",
                        "result": "命中 EVT-1002（血培养阳性）",
                    },
                    {
                        "step": 2,
                        "kind": "ACT",
                        "tool": "get_scoped_progress_notes",
                        "reason": "检查该检验结果是否已有对应医生的病程确认记录",
                        "result": "命中 EVT-PRE-ACK-1002（医生已查看并确认）",
                    },
                    {
                        "step": 3,
                        "kind": "VERIFY",
                        "tool": "FINISH",
                        "reason": "已观察到医生明确确认记录，提前终止调查，不触发待办告警",
                        "result": "outcome=CONFIRMED · 绑定原始证据 [EVT-1002, EVT-PRE-ACK-1002]",
                    },
                ],
            },
            {
                "id": "path_a_unacknowledged",
                "title": "路径 A：未确认阳性结果（3 步追查医嘱链，证据完备）",
                "trigger": "七步主演示第 4 步：患者 A 血培养阳性结果到达，尚未见医生响应",
                "outcome": "NEEDS_FOLLOWUP",
                "steps": [
                    {
                        "step": 1,
                        "kind": "ACT",
                        "tool": "get_scoped_labs",
                        "reason": "核对作用域内的匹配检验结果记录",
                        "result": "命中 EVT-1002（血培养阳性）",
                    },
                    {
                        "step": 2,
                        "kind": "ACT",
                        "tool": "get_scoped_progress_notes",
                        "reason": "检查该检验结果是否已有对应医生的病程确认记录",
                        "result": "空（当前可见范围内未查见确认记录）",
                    },
                    {
                        "step": 3,
                        "kind": "ACT",
                        "tool": "get_scoped_orders",
                        "reason": "未发现医生确认，继续追查医嘱与标本采集执行链补齐上下文",
                        "result": "命中 EVT-1001-ORDER 与 EVT-1001-EXECUTION",
                    },
                    {
                        "step": 4,
                        "kind": "VERIFY",
                        "tool": "FINISH",
                        "reason": "提交带完整证据链的待续办提醒，由 Guard 推进至 RESULT_AVAILABLE",
                        "result": "outcome=NEEDS_FOLLOWUP · 绑定 [EVT-1002, EVT-1001-ORDER, EVT-1001-EXECUTION]",
                    },
                ],
            },
        ],
        "failure_and_boundary_cases": [
            {
                "id": "boundary_no_memory",
                "title": "去结构化记忆消融导致跨事件全量漏检",
                "category": "机制消融实测",
                "summary": (
                    "当关闭 OpenLoop 与 WorkflowWaitRow 跨事件持久化记忆时，"
                    "系统无法在交班检查点关联早先查房计划与后续医嘱/检验事件，导致缺口召回率与交接完整性骤降。"
                ),
                "mitigation": "通过 SQLite/PostgreSQL 事务持久保存 ClinicalIntent、OpenLoop 与等待条件，跨重启与跨患者精确恢复。",
            },
            {
                "id": "boundary_hallucinated_evidence",
                "title": "模型编造未观察证据 ID 或越权工具调用被硬拦截",
                "category": "安全边界与反幻觉",
                "summary": (
                    "动态调查器对 FINISH 提交的每条 evidence_event_id 逐一比对本轮真实 ToolObservation.records，"
                    "对伪造 ID 返回 INVESTIGATION_UNOBSERVED_EVIDENCE，对白名单外工具返回 TOOL_NOT_ALLOWED。"
                ),
                "mitigation": "模型仅输出受限 JSON 动作候选，绝不具备直接写状态字段或篡改临床记录的权限。",
            },
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Aggregate frozen V2.0 evaluation reports into apps/web/src/data/evalSummary.json."
    )
    parser.add_argument(
        "--input-dir",
        type=Path,
        required=True,
        help="Directory containing manifest-100.json and the 4 frozen 100-case reports.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("apps/web/src/data/evalSummary.json"),
        help="Output JSON path consumed by the React showcase dashboard.",
    )
    parser.add_argument(
        "--write-subset-16",
        type=Path,
        help="Optional path to write the canonical stratified 16-case manifest JSON.",
    )
    args = parser.parse_args(argv)

    if args.write_subset_16:
        manifest_100 = load_manifest(args.input_dir / "manifest-100.json")
        subset = select_stratified_16(manifest_100.cases)
        canonical = [canonicalize(c) for c in subset]
        digest = sha256(
            json.dumps(canonical, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
                "utf-8"
            )
        ).hexdigest()
        write_json(
            args.write_subset_16,
            {
                "schema_version": "1.0",
                "seed": manifest_100.seed,
                "case_count": len(subset),
                "dataset_sha256": digest,
                "cases": canonical,
            },
        )

    summary = build_web_summary(args.input_dir)
    write_json(args.output, summary)
    print(f"Exported V2.0 web evaluation summary -> {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
