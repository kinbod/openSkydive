from __future__ import annotations

import hashlib

from conftest import OTHER_TOKEN, sample_report

PNG = b"fake"


def test_health_needs_no_token(client):
    assert client.get("/api/v1/health").json() == {"ok": True, "storage": "local"}


def test_runs_require_a_valid_project_token(client, auth):
    assert client.get("/api/v1/runs").status_code == 401
    assert client.get("/api/v1/runs", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/api/v1/runs", headers=auth).status_code == 200


def test_put_run_stores_cases_steps_assertions_and_findings(client, auth):
    response = client.put("/api/v1/runs/run-1", headers=auth, json=sample_report())
    assert response.status_code == 200, response.text
    assert response.json() == {"run_id": "run-1", "status": "stored", "findings": 1, "cases": 1}

    listing = client.get("/api/v1/runs", headers=auth).json()
    assert [(run["run_id"], run["mode"], run["findings"], run["cases"]) for run in listing["runs"]] == [
        ("run-1", "mixed", 1, 1)
    ]

    detail = client.get("/api/v1/runs/run-1", headers=auth).json()
    assert detail["target"]["url"] == "https://staging.example.test"
    assert detail["usage"]["calls"] == 12
    # Per-page control coverage is kept with the run and shown in the detail, not in the listing.
    assert detail["element_coverage"] == sample_report()["element_coverage"]
    assert "element_coverage" not in listing["runs"][0]
    assert detail["cases"][0]["case_key"] == "login-happy"
    assert detail["steps"][0]["locator"] == {"type": "text", "value": "Login"}
    assert detail["steps"][0]["assertions"][0]["passed"] is True
    assert detail["findings"][0]["title"] == "Cart badge does not update"
    assert detail["artifacts"][0] == {
        "artifact_id": "shot-1",
        "kind": "screenshot",
        "filename": "fail.png",
        "mime": "image/png",
        "size": 4,
        "sha256": "9f64a747e1b97f131fabb6b447296c9b6f0201e79fb3c5356e6c77e89b6a806a",
        "uploaded": False,
        "step_key": None,
        "finding_key": None,
        "url": "/api/v1/runs/run-1/artifacts/shot-1",
    }


def test_put_run_is_idempotent_and_replaces_children(client, auth):
    report = sample_report()
    assert client.put("/api/v1/runs/run-1", headers=auth, json=report).status_code == 200
    updated = sample_report(
        status="stopped",
        findings=[],
        steps=[],
        cases=[],
        artifacts=[],
        summary="Stopped by user",
    )
    assert client.put("/api/v1/runs/run-1", headers=auth, json=updated).status_code == 200
    detail = client.get("/api/v1/runs/run-1", headers=auth).json()
    assert detail["status"] == "stopped"
    assert detail["findings"] == []
    assert detail["steps"] == []
    assert detail["cases"] == []
    assert detail["artifacts"] == []


def test_runs_are_isolated_between_projects(client, auth):
    assert client.put("/api/v1/runs/run-1", headers=auth, json=sample_report()).status_code == 200
    other = {"Authorization": f"Bearer {OTHER_TOKEN}"}
    assert client.get("/api/v1/runs", headers=other).json()["runs"] == []
    assert client.get("/api/v1/runs/run-1", headers=other).status_code == 404
    conflict = client.put("/api/v1/runs/run-1", headers=other, json=sample_report(project_id=None))
    assert conflict.status_code == 409


def test_rejects_mismatched_ids_and_invalid_ids(client, auth):
    assert client.put("/api/v1/runs/run-1", headers=auth, json=sample_report(run_id="other")).status_code == 400
    assert client.put("/api/v1/runs/run-1", headers=auth, json=sample_report(project_id="p2")).status_code == 403
    assert client.put("/api/v1/runs/bad%20id", headers=auth, json=sample_report()).status_code == 422
    assert client.put("/api/v1/runs/run-1", headers=auth, json={"mode": "bogus"}).status_code == 422


def test_upload_artifact_before_or_after_report_is_idempotent(client, auth, tmp_path):
    headers = {
        **auth,
        "Content-Type": "image/png",
        "X-Artifact-Kind": "screenshot",
        "X-Artifact-Filename": "fail.png",
        "X-Artifact-Sha256": hashlib.sha256(PNG).hexdigest(),
        "X-Step-Key": "login-happy-1",
        "X-Finding-Key": "f-1",
    }
    response = client.put("/api/v1/runs/run-1/artifacts/shot-1", headers=headers, content=PNG)
    assert response.status_code == 200, response.text
    assert response.json()["size"] == 4
    assert response.json()["sha256"] == hashlib.sha256(PNG).hexdigest()

    assert client.put("/api/v1/runs/run-1", headers=auth, json=sample_report()).status_code == 200
    detail = client.get("/api/v1/runs/run-1", headers=auth).json()
    artifact = detail["artifacts"][0]
    assert artifact["uploaded"] is True
    assert artifact["step_key"] == "login-happy-1"
    assert artifact["finding_key"] == "f-1"

    stored = client.get("/api/v1/runs/run-1/artifacts/shot-1", headers=auth)
    assert stored.status_code == 200
    assert stored.content == PNG
    assert stored.headers["content-type"] == "image/png"

    # Re-uploading the same blob is safe.
    assert client.put("/api/v1/runs/run-1/artifacts/shot-1", headers=headers, content=PNG).status_code == 200
    assert len([item for item in (tmp_path / "artifacts").rglob("*") if item.is_file()]) == 1


def test_artifact_validation_limits_and_auth(client, auth):
    bad_sha = {**auth, "X-Artifact-Sha256": "0" * 64, "Content-Type": "image/png"}
    assert client.put("/api/v1/runs/run-1/artifacts/a1", headers=bad_sha, content=PNG).status_code == 422
    too_large = {**auth, "Content-Type": "image/png"}
    assert client.put("/api/v1/runs/run-1/artifacts/a1", headers=too_large, content=b"x" * 1025).status_code == 413
    assert client.get("/api/v1/runs/run-1/artifacts/a1", headers=auth).status_code == 404
    assert client.put("/api/v1/runs/run-1", headers=auth, json=sample_report()).status_code == 200
    other = {"Authorization": f"Bearer {OTHER_TOKEN}"}
    assert client.put("/api/v1/runs/run-1/artifacts/a1", headers={**other, "Content-Type": "image/png"}, content=b"x").status_code == 409
    assert client.get("/api/v1/runs/run-1/artifacts/a2", headers={**other, "Content-Type": "image/png"}).status_code == 404


def test_index_page_is_served(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "openSkydive testing runs" in response.text


def test_storage_rejects_path_traversal(tmp_path):
    from openskydive_test_backend.storage import LocalObjectStore

    store = LocalObjectStore(tmp_path)
    try:
        store.put("../escape", b"x", "text/plain")
    except ValueError:
        pass
    else:
        raise AssertionError("path traversal was allowed")
