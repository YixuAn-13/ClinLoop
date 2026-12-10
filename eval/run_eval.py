"""Run from the repository root: python -m eval.run_eval --count 100 --seed 20260928."""

from __future__ import annotations

import argparse
import re
import sys
from functools import partial
from pathlib import Path

from eval.baselines.providers import load_provider
from eval.config import ExperimentConfig
from eval.freeze_dataset import load_manifest, write_json
from eval.generators.cases import generate_cases
from eval.metrics.report import run_all_methods
from eval.replay.replayer import canonicalize


def main(argv=None) -> int:
    # Support the compact --count100/--seed20260928 form in the task request
    # as well as conventional argparse whitespace and = syntax.
    args = []
    for token in sys.argv[1:] if argv is None else argv:
        match = re.fullmatch(r"--(count|seed)(-?\d+)", token)
        args.extend([f"--{match[1]}", match[2]] if match else [token])
    parser = argparse.ArgumentParser(
        description="Synthetic ClinLoop evaluation (default model provider: MOCK)"
    )
    parser.add_argument("--count", type=int)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--manifest", type=Path, help="Replay a verified frozen dataset.")
    parser.add_argument("--limit", type=int, help="Replay the first N cases from the manifest.")
    parser.add_argument("--config", type=Path, help="Durable evaluation experiment settings.")
    parser.add_argument("--clinloop-runtime", choices=("legacy", "durable"))
    parser.add_argument("--agent-provider", choices=("scripted", "http"))
    parser.add_argument("--trigger-mode", choices=("event", "handoff"))
    parser.add_argument("--tool-policy", choices=("fixed", "dynamic"))
    parser.add_argument("--no-memory", action="store_true", help="Disable cross-event loop memory.")
    parser.add_argument("--output", type=Path, default=Path("artifacts/eval/report.json"))
    parser.add_argument(
        "--provider",
        help="Optional explicitly configured model provider module:factory; declares kind mock/real",
    )
    options = parser.parse_args(args)
    if options.manifest and (options.count is not None or options.seed is not None):
        parser.error("Use --limit to select a prefix of a frozen manifest")
    if options.limit is not None and (not options.manifest or options.limit < 0):
        parser.error("--limit requires a manifest and a nonnegative count")
    if options.clinloop_runtime == "legacy" and (
        options.agent_provider
        or options.config
        or options.trigger_mode
        or options.tool_policy
        or options.no_memory
    ):
        parser.error("durable experiment flags require --clinloop-runtime durable")
    try:
        manifest = load_manifest(options.manifest) if options.manifest else None
        seed = options.seed if options.seed is not None else 20260928
        if manifest:
            cases = manifest.cases[: options.limit]
            seed = manifest.seed
        else:
            count = options.count if options.count is not None else 100
            cases = generate_cases(count, seed)
        provider = load_provider(options.provider) if options.provider else None
        experiment = runtime_factory = None
        if (
            options.clinloop_runtime == "durable"
            or options.config
            or options.agent_provider
            or options.trigger_mode
            or options.tool_policy
            or options.no_memory
        ):
            from apps.api.app.settings import Settings
            from apps.worker.worker.providers import build_decision_provider
            from eval.baselines.durable import DurableClinLoopAdapter

            experiment = (
                ExperimentConfig.model_validate_json(options.config.read_bytes())
                if options.config
                else ExperimentConfig()
            )
            if options.agent_provider:
                experiment.agent_provider = options.agent_provider
            if options.trigger_mode:
                experiment.trigger_mode = options.trigger_mode
            if options.tool_policy:
                experiment.tool_policy = options.tool_policy
            if options.no_memory:
                experiment.memory_enabled = False
            model_provider = (
                build_decision_provider(Settings(clinloop_decision_mode="http"))
                if experiment.agent_provider == "http"
                else None
            )
            runtime_factory = partial(
                DurableClinLoopAdapter, experiment, model_provider=model_provider
            )
        report = run_all_methods(
            cases,
            provider,
            seed=seed,
            runtime_factory=runtime_factory,
            experiment=experiment,
            dataset_sha256=manifest.dataset_sha256 if manifest else None,
        )
        write_json(options.output, canonicalize(report))
    except Exception as exc:
        # Exceptions from external providers can contain credentials or raw
        # responses: report only exception type, not message/traceback.
        print(
            f"Evaluation failed ({type(exc).__name__}); no provider response or credentials logged.",
            file=sys.stderr,
        )
        return 1
    print(
        f"Evaluated {report.case_count} synthetic cases; baseline provider={report.methods['direct_llm'].provider_kind}; "
        f"ClinLoop={report.methods['ClinLoop'].provider_kind}; report={options.output}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
