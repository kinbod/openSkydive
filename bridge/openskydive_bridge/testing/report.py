"""Run reports, local artifact storage/queue and reliable idempotent upload to the backend."""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

import httpx

from .case_engine import CaseOutcome
from .explore import ExplorationResult


def _iso_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


class LocalArtifactStore:
    """Stores evidence files under `<root>/<artifact_id>/<filename>` and tracks their manifest."""

    def __init__(self, root: Path | str, run_id: str):
        self.root = Path(root)
        self.run_id = run_id
        self.root.mkdir(parents=True, exist_ok=True)
        self.artifacts: list[dict[str, Any]] = []
        self._counter = 0

    def add(
        self,
        data: bytes,
        *,
        kind: str,
        filename: str,
        mime: str = "application/octet-stream",
        step_key: str | None = None,
        finding_key: str | None = None,
    ) -> dict[str, Any]:
        self._counter += 1
        safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in filename)[-120:] or "artifact.bin"
        artifact_id = f"a{self._counter:04d}-{safe}"
        if any(item["artifact_id"] == artifact_id for item in self.artifacts):
            artifact_id = f"a{self._counter:04d}-{hashlib.sha256(str(time.time()).encode()).hexdigest()[:8]}-{safe}"
        directory = self.root / artifact_id
        directory.mkdir(parents=True, exist_ok=True)
        (directory / safe).write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        record = {
            "artifact_id": artifact_id,
            "kind": kind,
            "filename": safe,
            "mime": mime,
            "size": len(data),
            "sha256": digest,
            "step_key": step_key,
            "finding_key": finding_key,
        }
        self.artifacts.append(record)
        return record

    def manifest(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self.artifacts]

    def path_of(self, artifact_id: str) -> Path:
        directory = self.root / artifact_id
        if not directory.is_dir():
            raise KeyError(artifact_id)
        files = [item for item in directory.iterdir() if item.is_file()]
        if not files:
            raise KeyError(artifact_id)
        return files[0]

    def read(self, artifact_id: str) -> bytes:
        return self.path_of(artifact_id).read_bytes()

    @classmethod
    def existing(cls, root: Path | str, run_id: str, manifest: Iterable[Mapping[str, Any]]) -> "LocalArtifactStore":
        store = cls(root, run_id)
        store.artifacts = [dict(item) for item in manifest]
        return store


class ReportBuilder:
    """Accumulates configured case outcomes and/or exploration results into one backend report."""

    def __init__(
        self,
        *,
        run_id: str,
        project_id: str | None = None,
        target_url: str = "",
        browser: str = "chrome",
        profile: str = "fresh",
        name: str = "",
        charter: str = "",
        model: str = "",
        client_version: str = "",
        artifacts: Iterable[Mapping[str, Any]] = (),
    ):
        self.run_id = run_id
        self.project_id = project_id
        self.target_url = target_url
        self.browser = browser
        self.profile = profile
        self.name = name
        self.charter = charter
        self.model = model
        self.client_version = client_version
        self.cases: list[dict[str, Any]] = []
        self.steps: list[dict[str, Any]] = []
        self.findings: list[dict[str, Any]] = []
        self.coverage: list[str] = []
        self.element_coverage: list[dict[str, Any]] = []
        self.artifacts = [dict(item) for item in artifacts]
        self.usage = {"model_calls": 0, "cost_usd": 0.0}
        self.started_at: str | None = None
        self.ended_at: str | None = None
        self.explored = False

    def add_cases(self, outcomes: Sequence[CaseOutcome]) -> "ReportBuilder":
        for outcome in outcomes:
            self.cases.append(outcome.report)
            self.steps.extend(outcome.steps)
            self.usage["model_calls"] += outcome.usage_calls
            self.usage["cost_usd"] = round(self.usage["cost_usd"] + outcome.usage_cost_usd, 6)
            started, ended = outcome.report.get("started_at"), outcome.report.get("ended_at")
            if started and (self.started_at is None or started < self.started_at):
                self.started_at = started
            if ended and (self.ended_at is None or ended > self.ended_at):
                self.ended_at = ended
        return self

    def add_exploration(self, result: ExplorationResult) -> "ReportBuilder":
        self.steps.extend(result.steps)
        self.findings.extend(result.findings)
        self.coverage.extend(result.coverage)
        self.usage["model_calls"] += int(result.usage.get("model_calls", 0))
        self.usage["cost_usd"] = round(self.usage["cost_usd"] + float(result.usage.get("cost_usd", 0.0)), 6)
        if self.started_at is None or result.started_at < self.started_at:
            self.started_at = result.started_at
        if self.ended_at is None or result.ended_at > self.ended_at:
            self.ended_at = result.ended_at
        self.explored = True
        self._exploration_status = result.status
        self._exploration_summary = result.summary
        self._exploration_reason = result.stop_reason
        return self

    def set_element_coverage(self, pages: Iterable[Mapping[str, Any]]) -> "ReportBuilder":
        """Per page: the controls a run showed, how many were operated, and the ones nobody touched."""
        self.element_coverage = [dict(page) for page in pages]
        return self

    def set_artifacts(self, artifacts: Iterable[Mapping[str, Any]]) -> "ReportBuilder":
        self.artifacts = [dict(item) for item in artifacts]
        return self

    def build(self, *, status: str | None = None, summary: str | None = None) -> dict[str, Any]:
        if self.cases and self.explored:
            mode = "mixed"
        elif self.cases:
            mode = "cases"
        else:
            mode = "explore"
        if status is None:
            if any(case["status"] == "failed" for case in self.cases):
                status = "failed"
            elif self.explored and getattr(self, "_exploration_status", None) == "failed":
                status = "failed"
            elif self.explored and getattr(self, "_exploration_status", None) == "stopped":
                status = "stopped"
            else:
                status = "completed"
        if summary is None:
            parts: list[str] = []
            if self.cases:
                passed = sum(1 for case in self.cases if case["status"] == "passed")
                parts.append(f"{passed}/{len(self.cases)} case(s) passed")
            if hasattr(self, "_exploration_summary"):
                if self.findings:
                    parts.append(f"{len(self.findings)} finding(s)")
                if self._exploration_summary:
                    parts.append(self._exploration_summary)
            summary = "; ".join(parts) or "Run completed"
        report: dict[str, Any] = {
            "run_id": self.run_id,
            "mode": mode,
            "name": self.name,
            "charter": self.charter,
            "status": status,
            "target": {"url": self.target_url, "browser": self.browser, "profile": self.profile},
            "started_at": self.started_at or _iso_now(),
            "ended_at": self.ended_at or _iso_now(),
            "client_version": self.client_version,
            "model": self.model,
            "summary": summary,
            "usage": self.usage,
            "coverage": self.coverage,
            "element_coverage": self.element_coverage,
            "cases": self.cases,
            "steps": self.steps,
            "findings": self.findings,
            "artifacts": self.artifacts,
        }
        if self.project_id is not None:
            report["project_id"] = self.project_id
        if hasattr(self, "_exploration_reason"):
            report["stop_reason"] = self._exploration_reason
        return report


class ReportQueue:
    """Local-first store: writes report.json and artifacts under <root>/<run_id>/ for upload later."""

    def __init__(self, root: Path | str):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def run_dir(self, run_id: str) -> Path:
        if not run_id or any(ch in run_id for ch in "\\/:") or run_id in (".", ".."):
            raise ValueError("invalid run id")
        return self.root / run_id

    def artifact_store(self, run_id: str) -> LocalArtifactStore:
        return LocalArtifactStore(self.run_dir(run_id) / "artifacts", run_id)

    def enqueue(self, report: Mapping[str, Any]) -> Path:
        run_id = str(report["run_id"])
        directory = self.run_dir(run_id)
        directory.mkdir(parents=True, exist_ok=True)
        report_path = directory / "report.json"
        temp = directory / "report.json.tmp"
        temp.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        temp.replace(report_path)
        return report_path

    def load(self, run_id: str) -> dict[str, Any]:
        return json.loads((self.run_dir(run_id) / "report.json").read_text(encoding="utf-8"))

    def pending(self) -> list[str]:
        if not self.root.is_dir():
            return []
        pending: list[str] = []
        for directory in sorted(self.root.iterdir()):
            if directory.is_dir() and (directory / "report.json").is_file() and not (directory / ".uploaded").exists():
                pending.append(directory.name)
        return pending

    def mark_uploaded(self, run_id: str) -> None:
        (self.run_dir(run_id) / ".uploaded").write_text(_iso_now(), encoding="utf-8")

    def store_for(self, run_id: str) -> LocalArtifactStore:
        report = self.load(run_id)
        return LocalArtifactStore.existing(self.run_dir(run_id) / "artifacts", run_id, report.get("artifacts", []))

    def remove(self, run_id: str) -> None:
        shutil.rmtree(self.run_dir(run_id))


class UploadError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None):
        self.status = status
        super().__init__(message)


@dataclass(frozen=True)
class UploadResult:
    run_id: str
    artifacts: int
    attempts: int


class Uploader:
    """Uploads artifacts first, then the full report, with retries and idempotent PUTs."""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        client: httpx.Client | None = None,
        retries: int = 3,
        backoff: float = 0.5,
        sleep: Callable[[float], None] = time.sleep,
        timeout: float = 30.0,
    ):
        if not base_url or not token:
            raise ValueError("base_url and token are required")
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.client = client
        self.retries = max(1, retries)
        self.backoff = backoff
        self.sleep = sleep
        self.timeout = timeout

    def _headers(self, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self.token}"}
        if extra:
            headers.update(extra)
        return headers

    def _request(self, method: str, url: str, *, headers: Mapping[str, str], content: bytes | None = None) -> httpx.Response:
        last_error: Exception | None = None
        attempts = 0
        for attempt in range(self.retries):
            attempts += 1
            try:
                if self.client is not None:
                    response = self.client.request(method, url, headers=dict(headers), content=content)
                else:
                    with httpx.Client(timeout=self.timeout) as client:
                        response = client.request(method, url, headers=dict(headers), content=content)
                if response.status_code < 400:
                    return response
                if response.status_code not in (408, 429) and response.status_code < 500:
                    raise UploadError(f"backend refused {method} {url}: HTTP {response.status_code}", status=response.status_code)
                last_error = UploadError(f"backend error HTTP {response.status_code} for {method} {url}", status=response.status_code)
            except UploadError:
                raise
            except Exception as error:
                last_error = error
            if attempt + 1 < self.retries:
                self.sleep(self.backoff * (2 ** attempt))
        if isinstance(last_error, UploadError):
            raise last_error
        raise UploadError(f"upload failed for {method} {url}: {last_error}")

    def upload_run(self, report: Mapping[str, Any], store: LocalArtifactStore | None = None) -> UploadResult:
        run_id = str(report["run_id"])
        artifacts = list(report.get("artifacts", []))
        if store is not None and not artifacts:
            artifacts = store.manifest()
        attempts = 0
        for artifact in artifacts:
            artifact_id = str(artifact["artifact_id"])
            if store is None:
                raise UploadError("an artifact store is required to upload artifacts")
            data = store.read(artifact_id)
            headers = self._headers(
                {
                    "Content-Type": str(artifact.get("mime") or "application/octet-stream"),
                    "X-Artifact-Kind": str(artifact.get("kind") or "screenshot"),
                    "X-Artifact-Filename": str(artifact.get("filename") or artifact_id),
                    "X-Artifact-Sha256": str(artifact.get("sha256") or hashlib.sha256(data).hexdigest()),
                }
            )
            if artifact.get("step_key"):
                headers["X-Step-Key"] = str(artifact["step_key"])
            if artifact.get("finding_key"):
                headers["X-Finding-Key"] = str(artifact["finding_key"])
            url = f"{self.base_url}/api/v1/runs/{run_id}/artifacts/{artifact_id}"
            self._request("PUT", url, headers=headers, content=data)
            attempts += 1
        report_headers = self._headers({"Content-Type": "application/json"})
        body = json.dumps(dict(report), ensure_ascii=False, default=str).encode("utf-8")
        self._request("PUT", f"{self.base_url}/api/v1/runs/{run_id}", headers=report_headers, content=body)
        attempts += 1
        return UploadResult(run_id=run_id, artifacts=len(artifacts), attempts=attempts)

    def upload_pending(self, queue: ReportQueue) -> list[UploadResult]:
        results: list[UploadResult] = []
        for run_id in queue.pending():
            report = queue.load(run_id)
            store = queue.store_for(run_id)
            result = self.upload_run(report, store)
            queue.mark_uploaded(run_id)
            results.append(result)
        return results
