import json

import pytest


def test_manifest_freezes_exact_case_content_and_rejects_changes(tmp_path):
    from eval.freeze_dataset import load_manifest, main
    from eval.generators.cases import generate_cases

    file = tmp_path / "manifest.json"
    assert main(["--count", "4", "--seed", "42", "--output", str(file)]) == 0
    frozen = load_manifest(file)
    assert frozen.cases == generate_cases(4, 42)
    assert len(frozen.dataset_sha256) == 64
    payload = json.loads(file.read_text(encoding="utf-8"))
    payload["cases"][0]["events"][0]["payload"]["text"] = "changed"
    file.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="hash mismatch"):
        load_manifest(file)
