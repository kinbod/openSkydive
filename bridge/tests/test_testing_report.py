"""Tests for testing report building, local queue and backend upload."""

from __future__ import annotations

import json

import httpx
import pytest

from openskydive_bridge.testing.case_engine import CaseOutcome
from openskydive_bridge.testing.explore import ExplorationResult
from openskydive_bridge.testing.report import LocalArtifactStore, ReportBuilder, ReportQueue, UploadError, Uploader


def case_outcome(status="passed"):
    report = {
        "case_key": "login",
        "name": "Login",
        "status": status,
        "summary": "ok" if status == "passed" else "failed",
        "started_at": "2026-12-27T10:00:00Z",
        "ended_at": "2026-12-27T10:00:02Z",
        "duration_ms": 2000,
        "data": {"tags": ["smoke"]},
    }
    return CaseOutcome(
        report=report,
        steps=[{"step_id": "login-1", "case_key": "login", "seq": 1, "action": "goto", "title": "Open", "status": "passed", "assertions": []}],
        usage_calls=2,
        usage_cost_usd=0.03,
    )


def exploration(status="completed"):
    return ExplorationResult(
        status=status,
        summary="Explored",
        stop_reason="finished",
        started_at="2026-12-27T10:00:01Z",
        ended_at="2026-12-27T10:00:05Z",
        steps=[{"step_id": "explore-1", "case_key": None, "seq": 2, "action": "ai", "title": "Click", "status": "passed", "assertions": []}],
        findings=[{"finding_id": "finding-1", "title": "Bug", "severity": "medium", "confidence": 0.6, "status": "suspected", "url": "https://app.test/", "expected": "a", "actual": "b", "repro": []}],
        coverage=["https://app.test/"],
        usage={"model_calls": 3, "cost_usd": 0.04},
    )


def test_report_builder_merges_cases_and_exploration():
    store_artifacts = [{"artifact_id": "a1", "kind": "screenshot", "filename": "a.png", "mime": "image/png", "size": 1, "sha256": "x"}]
    builder = ReportBuilder(
        run_id="run-1",
        project_id="p1",
        target_url="https://app.test/",
        browser="chrome",
        profile="fresh",
        name="Mixed run",
        charter="Explore and verify",
        model="m",
        client_version="0.3.3",
        artifacts=store_artifacts,
    )
    builder.add_cases([case_outcome()])
    builder.add_exploration(exploration())
    report = builder.build()

    assert report["run_id"] == "run-1"
    assert report["mode"] == "mixed"
    assert report["status"] == "completed"
    assert report["started_at"] == "2026-12-27T10:00:00Z"
    assert report["ended_at"] == "2026-12-27T10:00:05Z"
    assert report["usage"] == {"model_calls": 5, "cost_usd": 0.07}
    assert report["coverage"] == ["https://app.test/"]
    assert [step["step_id"] for step in report["steps"]] == ["login-1", "explore-1"]
    assert report["findings"][0]["title"] == "Bug"
    assert report["artifacts"] == store_artifacts

    cases_only = ReportBuilder(run_id="r2", target_url="https://app.test/").add_cases([case_outcome()]).build()
    assert cases_only["mode"] == "cases"
    assert "project_id" not in cases_only

    explore_only = ReportBuilder(run_id="r3", target_url="https://app.test/").add_exploration(exploration("failed")).build()
    assert explore_only["mode"] == "explore"
    assert explore_only["status"] == "failed"

    failed_cases = ReportBuilder(run_id="r4", target_url="https://app.test/").add_cases([case_outcome("failed")]).build()
    assert failed_cases["status"] == "failed"


def test_artifact_store_and_queue_round_trip(tmp_path):
    queue = ReportQueue(tmp_path)
    store = queue.artifact_store("run-1")
    saved = store.add(b"hello", kind="log", filename="page.log", mime="text/plain", step_key="s-1", finding_key=None)
    assert saved["size"] == 5
    assert store.read(saved["artifact_id"]) == b"hello"
    assert store.path_of(saved["artifact_id"]).name == "page.log"

    report = ReportBuilder(run_id="run-1", target_url="https://app.test/").set_artifacts(store.manifest()).build()
    queue.enqueue(report)
    assert queue.pending() == ["run-1"]
    assert queue.load("run-1")["artifacts"] == store.manifest()

    restored = queue.store_for("run-1")
    assert restored.read(saved["artifact_id"]) == b"hello"
    queue.mark_uploaded("run-1")
    assert queue.pending() == []
    queue.remove("run-1")
    assert not queue.run_dir("run-1").exists()
    with pytest.raises(ValueError):
        queue.run_dir("../escape")


def test_uploader_uploads_artifacts_first_then_report_idempotently(tmp_path):
    queue = ReportQueue(tmp_path)
    store = queue.artifact_store("run-1")
    artifact = store.add(b"png-bytes", kind="screenshot", filename="shot.png", mime="image/png", step_key="login-1", finding_key="f-1")
    report = ReportBuilder(run_id="run-1", project_id="p1", target_url="https://app.test/").set_artifacts(store.manifest()).build()
    queue.enqueue(report)
    store = queue.store_for("run-1")

    seen: list[tuple[str, str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, dict(request.headers)))
        assert request.headers["authorization"] == "Bearer secret-token"
        if "/artifacts/" in request.url.path:
            assert request.content == b"png-bytes"
            assert request.headers["x-artifact-kind"] == "screenshot"
            assert request.headers["x-artifact-filename"] == "shot.png"
            assert request.headers["x-step-key"] == "login-1"
            assert request.headers["x-finding-key"] == "f-1"
            assert request.headers["x-artifact-sha256"] == artifact["sha256"]
        else:
            body = json.loads(request.content)
            assert body["run_id"] == "run-1"
            assert body["artifacts"][0]["artifact_id"] == artifact["artifact_id"]
        return httpx.Response(200, json={"ok": True})

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        uploader = Uploader("https://backend.test/", "secret-token", client=client, sleep=lambda _: None)
        results = uploader.upload_pending(queue)

    assert len(results) == 1
    assert results[0].run_id == "run-1"
    assert results[0].artifacts == 1
    assert [path for _, path, _ in seen] == [
        f"/api/v1/runs/run-1/artifacts/{artifact['artifact_id']}",
        "/api/v1/runs/run-1",
    ]
    assert queue.pending() == []
    assert "secret-token" not in str(results)


def test_uploader_retries_server_errors_but_not_client_errors(tmp_path):
    store = LocalArtifactStore(tmp_path / "artifacts", "run-1")
    saved = store.add(b"x", kind="screenshot", filename="x.png", mime="image/png")
    report = {"run_id": "run-1", "artifacts": store.manifest()}
    calls = []
    sleeps = []

    def flaky(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if len(calls) == 1:
            return httpx.Response(503)
        return httpx.Response(200, json={})

    with httpx.Client(transport=httpx.MockTransport(flaky)) as client:
        uploader = Uploader("https://backend.test", "tok", client=client, retries=3, sleep=sleeps.append)
        result = uploader.upload_run(report, store)
    assert result.run_id == "run-1"
    assert len(calls) == 3  # artifact retried once, then report
    assert sleeps == [0.5]

    def refused(request: httpx.Request) -> httpx.Response:
        calls.append("called")
        return httpx.Response(401, json={"detail": "invalid project token"})

    with httpx.Client(transport=httpx.MockTransport(refused)) as client:
        uploader = Uploader("https://backend.test", "bad", client=client, retries=3, sleep=sleeps.append)
        with pytest.raises(UploadError) as caught:
            uploader.upload_run(report, store)
    assert caught.value.status == 401
    assert "bad" not in str(caught.value)
