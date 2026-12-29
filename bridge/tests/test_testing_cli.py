"""CLI and testing protocol tests."""

from __future__ import annotations

import json
import re
from pathlib import Path

from openskydive_bridge.testing.__main__ import main as cli_main
from openskydive_bridge.testing.case_model import load_cases

ROOT = Path(__file__).parents[2]


def _protocol_events() -> list[dict]:
    text = (ROOT / "protocol" / "testing.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _emitted_event_types() -> set[str]:
    """The event kinds the testing package actually sends, read from the source that sends them."""
    emitted: set[str] = set()
    for source in (ROOT / "bridge" / "openskydive_bridge" / "testing").glob("*.py"):
        emitted.update(re.findall(r'(?:\.emit\(|events\()\{"type": "([a-z_]+)"', source.read_text(encoding="utf-8")))
    return emitted


def test_every_emitted_testing_event_has_a_protocol_fixture():
    emitted = _emitted_event_types()
    # The scan is the guard: if the package ever emits differently, this fails rather than quietly checking nothing.
    assert emitted, "the scan found no events: the testing package emits differently now"
    fixtures = {item["type"] for item in _protocol_events()}
    assert not emitted - fixtures, f"events with no protocol fixture: {sorted(emitted - fixtures)}"


def test_testing_protocol_fixtures_are_valid_json_lines_with_known_shape():
    lines = _protocol_events()
    assert len(lines) >= 5
    assert all(item["dir"] == "event" and isinstance(item["type"], str) for item in lines)
    # Only the runner's own two lines name the run; the engine and explorer speak of a case or a step.
    assert all("run_id" in item for item in lines if item["type"] in ("run_started", "run_finished"))
    assert all("run_id" not in item for item in lines if item["type"] in ("case_started", "step_finished", "finding", "explore_loop"))
    assert {item["type"] for item in lines} >= {"run_started", "step_finished", "step_retry", "finding", "run_finished", "run_stopped"}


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


def test_the_cli_exits_by_whether_the_run_passed(tmp_path, monkeypatch, capsys):
    from openskydive_bridge.testing import runner as runner_module

    request = tmp_path / "request.json"
    request.write_text(json.dumps({"casesYaml": "id: a\nname: A\nsteps:\n  - action: goto\n    url: /\n"}), encoding="utf-8")
    def answers(status):
        monkeypatch.setattr(runner_module, "run_session", lambda *a, **k: {"ok": True, "run_id": "r", "status": status, "summary": f"x {status}"})
        return cli_main(["run", "--request", str(request), "--queue", str(tmp_path / "q")])

    # The session ran and every case failed: a script that runs cases must see that, not only a crash.
    assert answers("failed") == 1
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["status"] == "failed"
    assert answers("stopped") == 1
    capsys.readouterr()
    assert answers("completed") == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["ok"] is True


def test_the_cli_writes_utf8_where_the_console_codepage_cannot(tmp_path, monkeypatch):
    # A Windows left in a legacy codepage gives a redirected stdout GBK. A report that quotes a page
    # holding an emoji then raised while printing the final result: every case had passed, and the
    # caller got a crash and no JSON at all -- the desktop reads that same line for its own answer.
    import io
    import sys

    from openskydive_bridge.testing import runner as runner_module

    said = "📅 When to meet — 页脚里的日历图标"
    monkeypatch.setattr(
        runner_module, "run_session",
        lambda *a, **k: {"ok": True, "run_id": "r", "status": "completed", "summary": said},
    )
    request = tmp_path / "request.json"
    request.write_text(json.dumps({"casesYaml": "id: a\nname: A\nsteps:\n  - action: goto\n    url: /\n"}), encoding="utf-8")

    sink = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(sink, encoding="gbk", errors="strict"))
    code = cli_main(["run", "--request", str(request), "--queue", str(tmp_path / "q")])
    sys.stdout.flush()
    written = sink.getvalue()  # read it while the wrapper is open: dropping it closes what is underneath
    assert code == 0
    lines = written.decode("utf-8").strip().splitlines()
    assert json.loads(lines[-1])["summary"] == said, lines[-1][:120]


def test_sample_cases_parse():
    # A minimal YAML document through the same parser the CLI and engine use.
    cases = load_cases("id: smoke\nname: Smoke\nsteps:\n  - action: goto\n    url: /\n")
    assert [case.id for case in cases] == ["smoke"]
