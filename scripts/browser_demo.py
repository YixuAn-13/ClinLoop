"""Verify and record the synthetic demo through the actual browser workbench."""

from __future__ import annotations

import argparse
import json
from datetime import timedelta
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

import httpx
from playwright.sync_api import expect, sync_playwright

from packages.contracts import utcnow
from packages.fixtures.live import demo_events, demo_order_events
from scripts.run_demo import DOCTOR, _json, _publish, _wait_for_job


def _acknowledge(page, client, button_name: str, expected: str) -> dict:
    with page.expect_response(
        lambda reply: (
            reply.request.method == "POST" and urlsplit(reply.url).path == "/api/v1/events"
        )
    ) as action:
        page.get_by_role("button", name=button_name, exact=True).click()
    assert action.value.status == 202
    event = action.value.request.post_data_json
    job = _wait_for_job(client, event["event_id"], 40)
    expect(page.get_by_text(expected, exact=True)).to_be_visible(timeout=12_000)
    return {"event_id": event["event_id"], "payload": event["payload"], "job": job}


def run_browser_walkthrough(client, page, *, web_url: str, output: Path) -> dict:
    runtime = _json(client.get("/api/v1/demo/status"))
    assert runtime["enabled"]
    assert _json(client.get("/api/v1/worklist", headers=DOCTOR)) == []
    assert _json(client.get("/api/v1/worklist/waiting", headers=DOCTOR)) == []
    page.goto(f"{web_url}/?view=overview", wait_until="domcontentloaded")
    expect(page.get_by_role("heading", name="循程 ClinLoop")).to_be_visible()
    page.get_by_role("link", name="打开医生工作台").click()
    page.get_by_role("button", name="填入演示医生").click()
    worklist = page.locator("#worklist")
    cards = worklist.locator("article")
    expect(worklist.get_by_text("暂无待继续事项")).to_be_visible()

    note_a, note_b, result_b, wrong_a, result_a, _response, drug_result = demo_events(
        utcnow() - timedelta(seconds=1), model=runtime["mode"] == "http"
    )
    jobs = []
    browser_latencies = {}

    def publish(record, summary: str | None = None):
        start = monotonic()
        jobs.append(_publish(client, record, 40))
        if summary is not None:
            expect(cards.filter(has_text=summary)).to_have_count(1, timeout=12_000)
            browser_latencies[record.event_id] = round((monotonic() - start) * 1_000)

    def capture(name: str, area) -> None:
        area.screenshot(path=output / name, animations="disabled")

    for plan in (note_a, note_b):
        publish(plan)
        for order_event in demo_order_events(plan):
            publish(order_event)
    expect(cards.get_by_role("button", name="查看等待")).to_have_count(2)
    capture("01-两位患者分别等待.png", worklist)

    publish(result_b, result_b.payload["text"])
    assert page.get_by_role("textbox", name="患者 ID", exact=True).input_value() == "P-1001"
    capture("02-患者B先返回.png", worklist)
    cards.filter(has_text=result_b.payload["text"]).get_by_role("button", name="查看事项").click()
    expect(page.get_by_role("textbox", name="患者 ID", exact=True)).to_have_value("P-1002")
    expect(page.locator("#encounter")).to_have_value("ENC-2002")

    publish(wrong_a)
    expect(cards.get_by_role("button", name="查看事项")).to_have_count(1)
    publish(result_a, result_a.payload["text"])
    expect(cards.get_by_role("button", name="查看事项")).to_have_count(2)
    b_confirmation = _acknowledge(page, client, "确认结果", "已确认本次结果。")
    expect(cards.get_by_role("button", name="查看事项")).to_have_count(1)

    cards.filter(has_text=result_a.payload["text"]).get_by_role("button", name="查看事项").click()
    expect(page.locator("#encounter")).to_have_value("ENC-2001")
    page.get_by_role("button", name="查看原始结果").click()
    drawer = page.get_by_role("dialog", name="证据与原始记录")
    expect(drawer.get_by_text(result_a.payload_ref, exact=True)).to_be_visible()
    capture("03-血培养原始证据.png", drawer)
    page.get_by_role("button", name="关闭证据").click()
    a_confirmation = _acknowledge(page, client, "确认并等待药敏", "已确认，继续等待药敏结果。")
    pending = _json(client.get("/api/v1/worklist/waiting", headers=DOCTOR))
    assert len(pending) == 1 and pending[0]["item_key"] == drug_result.payload["item_key"]
    expect(cards.get_by_role("heading", name=pending[0]["goal"], exact=True)).to_be_visible()
    capture("04-确认后等待药敏.png", worklist)

    publish(drug_result, drug_result.payload["text"])
    ready = _json(client.get("/api/v1/worklist", headers=DOCTOR))
    assert len(ready) == 1 and ready[0]["result_event_id"] == drug_result.event_id
    resumed = ready[0]
    assert resumed["plan_event_id"] == note_a.event_id
    cards.filter(has_text=drug_result.payload["text"]).get_by_role(
        "button", name="查看事项"
    ).click()
    page.get_by_role("link", name="查看运行轨迹").click()
    trace = _json(client.get(f"/api/v1/loops/{resumed['loop_id']}/trace"))
    assert any(
        run["trigger_event_id"] == drug_result.event_id and run["resumed_from_run_id"]
        for run in trace
    )
    expect(page.locator("#trace").get_by_text(f"触发事件 {drug_result.event_id}")).to_be_visible()
    capture("05-药敏恢复轨迹.png", page.locator("#trace"))

    with page.expect_response(
        lambda reply: reply.request.method == "POST" and "/handoff/draft" in reply.url
    ) as handoff_request:
        page.get_by_role("button", name="生成交接草稿", exact=True).click()
    assert handoff_request.value.ok
    draft = handoff_request.value.json()
    assert (
        resumed["loop_id"] in draft["loop_ids"]
        and resumed["result_evidence_id"] in draft["evidence_ids"]
    )
    page.get_by_role("button", name=resumed["result_evidence_id"], exact=True).click()
    expect(drawer.get_by_text(drug_result.payload_ref, exact=True)).to_be_visible()
    page.get_by_role("button", name="关闭证据").click()
    page.get_by_role("button", name="封存交接", exact=True).click()
    page.get_by_role("button", name="确认封存", exact=True).click()
    expect(page.get_by_text("交接已封存", exact=True)).to_be_visible()
    sealed = _json(client.get(f"/api/v1/handoff/{draft['handoff_id']}"))
    assert sealed["status"] == "SEALED"
    capture("06-医生封存交接.png", page.locator("#handoff"))
    return {
        "runtime": runtime,
        "jobs": jobs,
        "result_ingest_to_visible_ms": browser_latencies,
        "confirmations": [b_confirmation, a_confirmation],
        "handoff_id": sealed["handoff_id"],
        "handoff_state": sealed["status"],
        "handoff_evidence_ids": sealed["evidence_ids"],
        "resumed_loop": resumed,
        "trace": trace,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--web-url", default="http://127.0.0.1:5173")
    parser.add_argument("--output", type=Path, default=Path("artifacts/browser"))
    parser.add_argument("--video", action="store_true")
    args = parser.parse_args()
    for value in (args.api_url, args.web_url):
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or parsed.hostname not in {
            "127.0.0.1",
            "localhost",
            "::1",
        }:
            parser.error("Only loopback demo URLs are allowed")
    args.output.mkdir(parents=True, exist_ok=True)
    with (
        sync_playwright() as playwright,
        httpx.Client(base_url=args.api_url, timeout=8, trust_env=False) as client,
    ):
        browser = playwright.chromium.launch(channel="chrome")
        with browser.new_context(
            viewport={"width": 1600, "height": 1000},
            record_video_dir=args.output if args.video else None,
            record_video_size={"width": 1280, "height": 800} if args.video else None,
        ) as context:
            page = context.new_page()
            result = run_browser_walkthrough(
                client, page, web_url=args.web_url.rstrip("/"), output=args.output
            )
        if args.video and page.video:
            page.video.save_as(args.output / "ClinLoop-浏览器演示.webm")
            page.video.delete()
        browser.close()
    (args.output / "browser-run.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("Browser walkthrough verified:", args.output)


if __name__ == "__main__":
    main()
