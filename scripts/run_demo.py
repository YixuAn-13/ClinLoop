"""Publish the synthetic case through the API and wait for real worker results.

Run from the repository root with ``python -m scripts.run_demo``. This script
does not reset the database; use a fresh seeded database for each run.
"""

from __future__ import annotations

import argparse
import math
import sys
import time
from datetime import timedelta
from urllib.parse import urlsplit

import httpx

from packages.contracts import utcnow
from packages.fixtures.live import demo_events

DOCTOR = {"X-Actor-Id": "DR-001", "X-Actor-Role": "PHYSICIAN"}


class DemoError(RuntimeError):
    """The running services could not demonstrate the expected state."""


def _json(response, expected: int = 200):
    if response.status_code != expected:
        raise DemoError(f"HTTP {response.status_code}（期望 {expected}）: {response.text}")
    return response.json()


def _step(title: str, auto: bool) -> None:
    print(f"\n{title}", flush=True)
    if not auto:
        input("按 Enter 继续；Ctrl+C 退出：")


def _wait_for_job(client, event_id: str, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = _json(client.get(f"/api/v1/events/{event_id}/processing"))
        if last["status"] == "DONE":
            if last.get("diagnostic"):
                raise DemoError(f"事件 {event_id} 已保存，但调查需要核对：{last['diagnostic']}")
            print(f"  事件 {event_id}：已处理（尝试 {last['attempts']} 次）", flush=True)
            return
        if last["status"] == "FAILED":
            raise DemoError(
                f"事件 {event_id} 处理失败：{last['last_error']}；尝试 {last['attempts']} 次"
            )
        time.sleep(0.2)
    raise DemoError(f"等待事件 {event_id} 超时；最近状态：{last}。请检查 Worker 是否运行。")


def _publish(client, record, timeout: float) -> None:
    response = client.post(
        "/api/v1/events",
        json=record.model_dump(mode="json"),
        headers={"X-Actor-Id": record.actor.actor_id, "X-Actor-Role": record.actor.role},
    )
    if response.status_code == 409:
        raise DemoError(f"事件 {record.event_id} 已存在；请使用新的演示数据库，避免混用不同轮次。")
    _json(response, 202)
    _wait_for_job(client, record.event_id, timeout)


def _worklist(client, expected: set[str]) -> list[dict]:
    items = _json(client.get("/api/v1/worklist", headers=DOCTOR))
    found = {item["result_event_id"] for item in items}
    if found != expected or len(items) != len(expected):
        raise DemoError(f"待继续列表与预期不符：实际 {sorted(found)}，预期 {sorted(expected)}")
    print(
        "  待我继续："
        + (
            "；".join(
                f"{item['patient_id']} / {item['goal']} / 结果 {item['result_event_id']}"
                for item in items
            )
            or "暂无"
        ),
        flush=True,
    )
    return items


def run_demo(client, *, auto: bool = False, timeout: float = 15) -> dict:
    """Run the public API scenario with an existing HTTP client."""
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be finite and positive")
    print("ClinLoop 合成病例演示｜脚本化决策｜所有事件通过本地 API 提交", flush=True)
    events = demo_events(utcnow() - timedelta(seconds=1))
    a_note, b_note, b_result, wrong, a_result, response, susceptibility = events
    b_id, a_id, s_id = b_result.event_id, a_result.event_id, susceptibility.event_id
    _worklist(client, set())

    _step("1. 两位患者的查房计划进入系统", auto)
    _publish(client, a_note, timeout)
    _publish(client, b_note, timeout)
    _worklist(client, set())

    _step("2. 患者 B 的检查结果先到", auto)
    _publish(client, b_result, timeout)
    _worklist(client, {b_id})

    _step("3. 患者 A 的其他标本结果到达，不应唤醒原计划", auto)
    _publish(client, wrong, timeout)
    _worklist(client, {b_id})

    _step("4. 患者 A 的血培养结果到达，并检查重复事件", auto)
    _publish(client, a_result, timeout)
    items = _worklist(client, {a_id, b_id})
    first = next(item for item in items if item["result_event_id"] == a_id)
    duplicate = client.post(
        "/api/v1/events",
        json=a_result.model_dump(mode="json"),
        headers={"X-Actor-Id": a_result.actor.actor_id, "X-Actor-Role": a_result.actor.role},
    )
    if duplicate.status_code != 409:
        raise DemoError(f"重复事件预期返回 409，实际为 {duplicate.status_code}")
    print(f"  重复提交 {a_id}：HTTP 409，未生成第二条待办", flush=True)

    _step("5. 模拟医生确认该结果，并等待同一标本的药敏", auto)
    response.payload["loop_id"] = first["loop_id"]
    _publish(client, response, timeout)
    _worklist(client, {b_id})

    _step("6. 药敏结果到达，患者 A 再次进入待继续列表", auto)
    _publish(client, susceptibility, timeout)
    items = _worklist(client, {s_id, b_id})
    followup = next(item for item in items if item["result_event_id"] == s_id)
    source = _json(client.get(f"/api/v1/evidence/{followup['result_evidence_id']}/source"))
    if source["event_id"] != s_id or followup["plan_event_id"] != a_note.event_id:
        raise DemoError("恢复事项的原计划或结果来源与预期不符")
    trace = _json(client.get(f"/api/v1/loops/{followup['loop_id']}/trace"))
    if not any(run["resumed_from_run_id"] and run["tool_calls"] for run in trace):
        raise DemoError(f"事项 {followup['loop_id']} 缺少可追溯的恢复运行")
    print(
        f"  原计划 {followup['plan_event_id']}；来源 {source['payload_ref']}；"
        f"证据 {followup['result_evidence_id']}；事项 {followup['loop_id']}",
        flush=True,
    )
    print("  运行记录：" + "、".join(run["run_id"] for run in trace), flush=True)

    _step("7. 生成患者 A 的交接草稿", auto)
    draft = _json(
        client.post(
            "/api/v1/patients/P-1001/handoff/draft",
            params={"encounter_id": "ENC-2001"},
            headers=DOCTOR,
        )
    )
    if followup["loop_id"] not in draft["loop_ids"] or (
        followup["result_evidence_id"] not in draft["evidence_ids"]
    ):
        raise DemoError(f"交接草稿 {draft['handoff_id']} 缺少当前事项或证据")
    print(f"  草稿 {draft['handoff_id']}：{draft['status']}", flush=True)
    for key, label in (
        ("situation", "现状"),
        ("background", "背景"),
        ("assessment", "评估"),
        ("recommendation", "建议"),
    ):
        print(f"  {label}：{draft[key]}", flush=True)
    if not auto:
        decision = input("请人工核对草稿及证据；确认封存请输入 yes，其余输入保留草稿：")
        if decision.strip().lower() == "yes":
            draft = _json(
                client.post(f"/api/v1/handoff/{draft['handoff_id']}/seal", headers=DOCTOR)
            )
            print(f"  交接状态：{draft['status']}", flush=True)
    else:
        print("  自动演示保留草稿，封存需由医生审核后操作。", flush=True)
    return {"followup": followup, "trace": trace, "handoff": draft}


def main() -> int:
    parser = argparse.ArgumentParser(description="通过本地 API 逐步运行 ClinLoop 合成病例。")
    parser.add_argument("--auto", action="store_true", help="自动执行全部步骤，保留交接草稿")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="本地 API 地址")
    parser.add_argument("--timeout", type=float, default=15, help="每个事件等待秒数")
    args = parser.parse_args()
    parsed = urlsplit(args.base_url)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in {
        "127.0.0.1",
        "localhost",
        "::1",
    }:
        parser.error("base-url 必须是本机 HTTP 地址")
    try:
        with httpx.Client(base_url=args.base_url, timeout=5, trust_env=False) as client:
            run_demo(client, auto=args.auto, timeout=args.timeout)
    except (DemoError, httpx.HTTPError, ValueError) as exc:
        print(f"演示未完成：{exc}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\n演示已停止；已提交的事件保留在当前数据库。", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
