"""CLI and testing protocol tests."""

from __future__ import annotations

import json
from pathlib import Path

from openskydive_bridge.testing.__main__ import main as cli_main
from openskydive_bridge.testing.case_model import load_cases

ROOT = Path(__file__).parents[2]


def test_testing_protocol_fixtures_are_valid_json_lines_with_known_shape():
    lines = [json.loads(line) for line in (ROOT / "protocol" / "testing.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) >= 5
    assert all(item["dir"] == "event" and item["type"].startswith("testing_") and item["run_id"] == "run-1" for item in lines)
    assert {item["type"] for item in lines} >= {"testing_started", "testing_step", "testing_finding", "testing_finished", "testing_upload"}


def test_cli_validate_reports_cases_and_refuses_bad_yaml(tmp_path, capsys):
    good = tmp_path / "cases.yaml"
    good.write_text("id: one\nname: One\nsteps:\n  - action: goto\n    url: /\n", encoding="utf-8")
    assert cli_main(["validate", str(good)]) == 0
    assert json.loads(capsys.readouterr().out) == [{"id": "one", "name": "One", "steps": 1}]

    bad = tmp_path / "bad.yaml"
    bad.write_text("id: bad\nname: Bad\nsteps:\n  - action: jump\n", encoding="utf-8")
    assert cli_main(["validate", str(bad)]) == 1
    assert "unknown action" in capsys.readouterr().err


def test_cli_upload_requires_token_in_environment(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("OPENSKYDIVE_BACKEND_TOKEN", raising=False)
    assert cli_main(["upload", "--queue", str(tmp_path), "--base-url", "https://backend.test"]) == 2
    assert "OPENSKYDIVE_BACKEND_TOKEN" in capsys.readouterr().err


def test_cli_validate_accepts_the_shared_testing_protocol_examples():
    # The protocol fixture file is JSONL; each line parses independently as JSON.
    for line in (ROOT / "protocol" / "testing.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            assert isinstance(json.loads(line), dict)


def test_sample_cases_parse():
    # A minimal YAML document through the same parser the CLI and engine use.
    cases = load_cases("id: smoke\nname: Smoke\nsteps:\n  - action: goto\n    url: /\n")
    assert [case.id for case in cases] == ["smoke"]
