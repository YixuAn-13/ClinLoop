"""Verify the clinic demo from an independent MCP SDK client."""

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from mcp import Client

TOOLS = (
    "get_patient_snapshot",
    "get_recent_events",
    "get_orders",
    "get_labs",
    "get_consults",
    "get_progress_notes",
    "get_handoff",
    "get_patient_evidence",
)


async def verify(endpoint: str) -> dict:
    scope = {
        "patient_id": "P-1001",
        "encounter_id": "ENC-2001",
        "as_of": datetime.now(UTC).isoformat(),
    }
    observations = {}
    async with asyncio.timeout(15), Client(endpoint, mode="legacy") as client:
        listed = await client.list_tools()
        names = sorted(tool.name for tool in listed.tools)
        if names != sorted(TOOLS) or not all(
            tool.annotations and tool.annotations.read_only_hint for tool in listed.tools
        ):
            raise RuntimeError("Expected eight read-only ClinLoop tools")
        for name in TOOLS:
            args = dict(scope)
            if name in {"get_orders", "get_labs", "get_progress_notes"}:
                args["item_key"] = "SPEC-3001:BLOOD_CULTURE"
            if name == "get_progress_notes":
                args["result_event_id"] = "EVT-1002"
            response = await client.call_tool(name, args)
            observed = response.structured_content
            if response.is_error or not observed or not observed["ok"]:
                raise RuntimeError(f"{name} failed: {observed}")
            observations[name] = observed
        protocol_version = client.protocol_version
    expected = {
        "get_labs": {"EVT-1002"},
        "get_orders": {"EVT-1001-ORDER", "EVT-1001-EXECUTION"},
    }
    for name, required in expected.items():
        actual = {record["event_id"] for record in observations[name]["records"]}
        if not required <= actual:
            raise RuntimeError(f"Advance the demonstration through step 4 before running {name}")
    return {
        "endpoint": endpoint,
        "protocol_version": protocol_version,
        "tools": names,
        "observations": observations,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", default="http://127.0.0.1:8001/mcp")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = json.dumps(asyncio.run(verify(args.endpoint)), ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output + "\n", encoding="utf-8")
    else:
        print(output)


if __name__ == "__main__":
    main()
