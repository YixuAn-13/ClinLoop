"""Freeze the exact synthetic evaluation cases and verify them before replay."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Literal

from pydantic import model_validator

from eval.generators.cases import generate_cases
from eval.models import SyntheticCase
from packages.contracts.models import StrictModel


def _dataset_hash(cases: list[SyntheticCase]) -> str:
    contents = json.dumps(
        [case.model_dump(mode="json") for case in cases],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(contents.encode("utf-8")).hexdigest()


class DatasetManifest(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    seed: int
    case_count: int
    dataset_sha256: str
    cases: list[SyntheticCase]

    @model_validator(mode="after")
    def _verify_contents(self) -> DatasetManifest:
        if len(self.cases) != self.case_count or _dataset_hash(self.cases) != self.dataset_sha256:
            raise ValueError("dataset hash mismatch")
        if (
            len({case.case_id for case in self.cases}) != self.case_count
            or len({case.patient_id for case in self.cases}) != self.case_count
        ):
            raise ValueError("frozen cases require unique case and patient identifiers")
        return self


def load_manifest(path: Path) -> DatasetManifest:
    return DatasetManifest.model_validate_json(path.read_bytes())


def write_json(path: Path, data: Any) -> None:
    payload = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".eval-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Freeze and hash the exact synthetic replay cases."
    )
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument("--seed", type=int, default=20260928)
    parser.add_argument("--output", type=Path, default=Path("artifacts/eval/manifest.json"))
    args = parser.parse_args(argv)
    cases = generate_cases(args.count, args.seed)
    manifest = DatasetManifest(
        seed=args.seed, case_count=len(cases), dataset_sha256=_dataset_hash(cases), cases=cases
    )
    write_json(args.output, manifest.model_dump(mode="json"))
    print(f"Frozen {manifest.case_count} cases, SHA-256 {manifest.dataset_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
