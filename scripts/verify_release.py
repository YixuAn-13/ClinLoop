"""Verify the course demo without a model API credential."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    npm = "npm.cmd" if os.name == "nt" else "npm"
    python = sys.executable
    web = root / "apps" / "web"
    with TemporaryDirectory(prefix="clinloop-verify-") as temp:
        manifest = Path(temp) / "manifest.json"
        checks = [
            (root, [python, "-m", "ruff", "check", "."]),
            (root, [python, "-m", "ruff", "format", "--check", "."]),
            (root, [python, "-m", "pytest", "-q"]),
            (web, [npm, "run", "lint"]),
            (web, [npm, "run", "format:check", "--", "--end-of-line", "auto"]),
            (web, [npm, "run", "test", "--", "--run"]),
            (web, [npm, "run", "build"]),
            (
                root,
                [python, "-m", "eval.freeze_dataset", "--count", "8", "--output", str(manifest)],
            ),
            (
                root,
                [
                    python,
                    "-m",
                    "eval.run_eval",
                    "--manifest",
                    str(manifest),
                    "--clinloop-runtime",
                    "durable",
                    "--agent-provider",
                    "scripted",
                    "--output",
                    str(Path(temp) / "report.json"),
                ],
            ),
        ]
        for cwd, command in checks:
            print(f"\n> {' '.join(command)}", flush=True)
            result = subprocess.run(command, cwd=cwd)
            if result.returncode:
                return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
