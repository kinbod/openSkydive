from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))

from openskydive_test_backend.auth import hash_token  # noqa: E402
from openskydive_test_backend.config import Settings  # noqa: E402
from openskydive_test_backend.models import Project  # noqa: E402
from openskydive_test_backend.storage import LocalObjectStore  # noqa: E402

TOKEN = "osk_test_token"
OTHER_TOKEN = "osk_other_token"


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        storage="local",
        local_dir=tmp_path / "artifacts",
        s3_endpoint=None,
        s3_bucket="unused",
        s3_access_key=None,
        s3_secret_key=None,
        s3_region="us-east-1",
        s3_prefix="",
        max_artifact_bytes=1024,
        bootstrap_token=None,
        bootstrap_project="default",
    )


@pytest.fixture
def app(settings):
    from openskydive_test_backend.app import create_app

    application = create_app(settings, store=LocalObjectStore(settings.local_dir))
    with application.state.sessionmaker() as session:
        session.add(Project(id="p1", name="Project one", token_hash=hash_token(TOKEN)))
        session.add(Project(id="p2", name="Project two", token_hash=hash_token(OTHER_TOKEN)))
        session.commit()
    return application


@pytest.fixture
def client(app):
    from fastapi.testclient import TestClient

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def auth():
    return {"Authorization": f"Bearer {TOKEN}"}


def sample_report(**overrides):
    report = {
        "run_id": "run-1",
        "project_id": "p1",
        "mode": "mixed",
        "name": "Checkout exploratory run",
        "charter": "Explore checkout and verify login",
        "status": "completed",
        "target": {"url": "https://staging.example.test", "browser": "chrome", "profile": "fresh"},
        "started_at": "2026-12-27T10:00:00Z",
        "ended_at": "2026-12-27T10:05:00Z",
        "client_version": "0.3.3",
        "model": "openai/gpt-5",
        "summary": "Found one issue",
        "usage": {"calls": 12, "tokens": 3456, "cost_usd": 0.12},
        "coverage": ["/", "/cart"],
        "element_coverage": [
            {"url": "https://staging.example.test/", "seen": 3, "operated": 1, "missing": [{"selector": "#docs", "tag": "a", "role": "link", "name": "Docs"}]}
        ],
        "cases": [{"case_key": "login-happy", "name": "Login", "status": "passed", "duration_ms": 1200}],
        "steps": [
            {
                "step_id": "login-happy-1",
                "case_key": "login-happy",
                "seq": 1,
                "action": "click",
                "title": "Click login",
                "status": "passed",
                "url": "https://staging.example.test/login",
                "page_title": "Login",
                "locator": {"type": "text", "value": "Login"},
                "result": {"matched": "text"},
                "duration_ms": 320,
                "assertions": [
                    {"kind": "textVisible", "expected": "Welcome", "actual": "Welcome", "passed": True, "message": ""}
                ],
            }
        ],
        "findings": [
            {
                "finding_id": "f-1",
                "title": "Cart badge does not update",
                "severity": "medium",
                "confidence": 0.8,
                "status": "suspected",
                "url": "https://staging.example.test/cart",
                "expected": "Badge shows 1",
                "actual": "Badge shows 0",
                "repro": ["Add item", "Check badge"],
            }
        ],
        "artifacts": [
            {"artifact_id": "shot-1", "kind": "screenshot", "filename": "fail.png", "mime": "image/png", "size": 4, "sha256": "9f64a747e1b97f131fabb6b447296c9b6f0201e79fb3c5356e6c77e89b6a806a"},
        ],
    }
    report.update(overrides)
    return report
