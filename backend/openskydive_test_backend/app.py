"""HTTP API for storing testing runs, findings and evidence artifacts."""

from __future__ import annotations

import hashlib
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import hash_token, make_auth_dependency
from .config import Settings
from .db import Base, make_engine, make_sessionmaker
from .models import Artifact, Assertion, CaseResult, Finding, Project, Run, Step
from .schemas import RunReport
from .storage import LocalObjectStore, ObjectStore, S3ObjectStore, store_from_settings

log = logging.getLogger("openskydive_test_backend")

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

INDEX_HTML = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<title>openSkydive testing runs</title>
<style>
  body { font: 14px system-ui, sans-serif; margin: 2rem; max-width: 1100px; color: #1f2933; }
  input, button { padding: .5rem .7rem; font: inherit; }
  table { border-collapse: collapse; width: 100%; margin-top: 1rem; }
  th, td { text-align: left; padding: .45rem .6rem; border-bottom: 1px solid #d9e2ec; }
  pre { background: #f4f6f8; padding: 1rem; overflow: auto; max-height: 460px; }
</style>
<h1>openSkydive testing runs</h1>
<p><label>Project token <input id="token" type="password" size="44" autocomplete="off"></label>
<button id="load">Load runs</button></p>
<p id="status"></p>
<table><thead><tr><th>Run</th><th>Mode</th><th>Status</th><th>Name</th><th>Started</th><th>Findings</th></tr></thead><tbody id="runs"></tbody></table>
<h2>Details</h2><pre id="detail">Select a run.</pre>
<script>
const $ = (id) => document.getElementById(id);
const api = async (path) => {
  const r = await fetch(path, {headers: {Authorization: "Bearer " + $("token").value}});
  if (!r.ok) throw new Error(r.status + " " + await r.text());
  return r.json();
};
$("load").onclick = async () => {
  try {
    localStorage.setItem("openskydiveBackendToken", $("token").value);
    const data = await api("/api/v1/runs");
    $("status").textContent = data.runs.length + " run(s)";
    $("runs").replaceChildren(...data.runs.map((run) => {
      const tr = document.createElement("tr");
      for (const value of [run.run_id, run.mode, run.status, run.name || run.charter, run.started_at || "", run.findings]) {
        const td = document.createElement("td"); td.textContent = value; tr.append(td);
      }
      tr.style.cursor = "pointer";
      tr.onclick = async () => { $("detail").textContent = JSON.stringify(await api("/api/v1/runs/" + encodeURIComponent(run.run_id)), null, 2); };
      return tr;
    }));
  } catch (e) { $("status").textContent = String(e); }
};
$("token").value = localStorage.getItem("openskydiveBackendToken") || "";
</script>
</html>"""


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _check_id(value: str, what: str) -> str:
    if not ID_RE.fullmatch(value):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"invalid {what}")
    return value


def _run_summary(run: Run, finding_count: int = 0, case_count: int = 0) -> dict[str, Any]:
    return {
        "run_id": run.id,
        "project_id": run.project_id,
        "mode": run.mode,
        "name": run.name,
        "charter": run.charter,
        "status": run.status,
        "target": {"url": run.target_url, "browser": run.browser, "profile": run.profile},
        "started_at": run.started_at,
        "ended_at": run.ended_at,
        "client_version": run.client_version,
        "model": run.model,
        "summary": run.summary,
        "usage": run.usage,
        "coverage": run.coverage,
        "findings": finding_count,
        "cases": case_count,
        "uploaded_at": run.uploaded_at.isoformat() if run.uploaded_at else None,
        "updated_at": run.updated_at.isoformat() if run.updated_at else None,
    }


def _decorate_artifact(artifact: Artifact) -> dict[str, Any]:
    return {
        "artifact_id": artifact.artifact_id,
        "kind": artifact.kind,
        "filename": artifact.filename,
        "mime": artifact.mime,
        "size": artifact.size,
        "sha256": artifact.sha256,
        "uploaded": artifact.uploaded,
        "step_key": artifact.step_key,
        "finding_key": artifact.finding_key,
    }


def _artifact_url(run_id: str, artifact_id: str) -> str:
    return f"/api/v1/runs/{run_id}/artifacts/{artifact_id}"


def _replace_children(session: Session, run: Run, report: RunReport) -> None:
    # Replace child rows in place; the run row keeps its identity and uploaded_at.
    for model in (CaseResult, Step, Assertion, Finding):
        session.query(model).filter(model.run_id == run.id).delete(synchronize_session=False)

    for case in report.cases:
        session.add(
            CaseResult(
                run_id=run.id,
                case_key=case.case_key[:200],
                name=case.name,
                status=case.status,
                summary=case.summary,
                started_at=case.started_at,
                ended_at=case.ended_at,
                duration_ms=case.duration_ms,
                data=case.data,
            )
        )

    for step in report.steps:
        step_key = step.step_id or f"{step.case_key or 'run'}-{step.seq}"
        session.add(
            Step(
                run_id=run.id,
                case_key=step.case_key,
                seq=step.seq,
                step_key=step_key,
                action=step.action,
                title=step.title,
                status=step.status,
                url=step.url,
                page_title=step.page_title,
                locator=step.locator,
                result=step.result,
                error=step.error,
                started_at=step.started_at,
                ended_at=step.ended_at,
                duration_ms=step.duration_ms,
            )
        )
        for index, assertion in enumerate(step.assertions):
            session.add(
                Assertion(
                    run_id=run.id,
                    case_key=step.case_key,
                    step_seq=step.seq,
                    kind=assertion.kind,
                    expected={"value": assertion.expected},
                    actual={"value": assertion.actual},
                    passed=assertion.passed,
                    message=assertion.message,
                )
            )

    for finding in report.findings:
        data = dict(finding.data)
        data.setdefault("finding_id", finding.finding_id or finding.title)
        session.add(
            Finding(
                run_id=run.id,
                finding_key=(finding.finding_id or finding.title)[:200],
                title=finding.title,
                severity=finding.severity,
                confidence=finding.confidence,
                status=finding.status,
                url=finding.url,
                expected=finding.expected,
                actual=finding.actual,
                repro=finding.repro,
                created_at=finding.created_at,
                data=data,
            )
        )

    # Artifacts may arrive before or after the report. Keep uploaded blobs; update manifest metadata.
    session.query(Artifact).filter(Artifact.run_id == run.id, Artifact.uploaded.is_(False)).delete(synchronize_session=False)
    for artifact in report.artifacts:
        artifact_id = _check_id(artifact.artifact_id, "artifact_id")
        row = session.get(Artifact, (run.id, artifact_id))
        if row is None:
            row = Artifact(
                run_id=run.id,
                artifact_id=artifact_id,
                project_id=run.project_id,
                kind=artifact.kind,
                filename=artifact.filename,
                mime=artifact.mime,
                size=artifact.size,
                sha256=artifact.sha256,
                step_key=artifact.step_key,
                finding_key=artifact.finding_key,
                uploaded=False,
            )
            session.add(row)
        else:
            row.kind = artifact.kind or row.kind
            row.filename = artifact.filename or row.filename
            row.mime = artifact.mime or row.mime
            if artifact.size:
                row.size = artifact.size
            if artifact.sha256:
                row.sha256 = artifact.sha256
            if artifact.step_key is not None:
                row.step_key = artifact.step_key
            if artifact.finding_key is not None:
                row.finding_key = artifact.finding_key


def create_app(
    settings: Settings | None = None,
    *,
    store: ObjectStore | None = None,
    sessionmaker=None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker or make_sessionmaker(engine)
    object_store = store if store is not None else store_from_settings(settings)

    def get_session() -> Iterator[Session]:
        session = SessionLocal()
        try:
            yield session
        finally:
            session.close()

    auth = make_auth_dependency(get_session)

    app = FastAPI(title="openSkydive testing backend", version="0.1.0")
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessionmaker = SessionLocal
    app.state.store = object_store

    def ensure_bootstrap() -> None:
        if not settings.bootstrap_token:
            return
        with SessionLocal() as session:
            existing = session.execute(select(Project).where(Project.token_hash == hash_token(settings.bootstrap_token))).scalar_one_or_none()
            if existing is None:
                session.add(Project(id=settings.bootstrap_project, name=settings.bootstrap_project, token_hash=hash_token(settings.bootstrap_token)))
                session.commit()

    ensure_bootstrap()

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return INDEX_HTML

    @app.get("/api/v1/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "storage": settings.storage}

    @app.put("/api/v1/runs/{run_id}")
    def put_run(
        run_id: str,
        report: RunReport,
        session: Session = Depends(get_session),
        project: Project = Depends(auth),
    ) -> dict[str, Any]:
        _check_id(run_id, "run_id")
        if report.run_id is not None and report.run_id != run_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="run_id in body does not match URL")
        if report.project_id is not None and report.project_id != project.id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="project_id in body does not match token project")
        run = session.get(Run, run_id)
        if run is not None and run.project_id != project.id:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="run belongs to another project")
        if run is None:
            run = Run(id=run_id, project_id=project.id)
            session.add(run)
        target = report.target
        run.mode = report.mode
        run.name = report.name
        run.charter = report.charter
        run.status = report.status
        run.target_url = target.url
        run.browser = target.browser
        run.profile = target.profile
        run.started_at = report.started_at
        run.ended_at = report.ended_at
        run.client_version = report.client_version
        run.model = report.model
        run.summary = report.summary
        run.usage = report.usage
        run.coverage = report.coverage
        run.element_coverage = report.element_coverage
        run.uploaded_at = datetime.now(timezone.utc)
        try:
            _replace_children(session, run, report)
        except HTTPException:
            raise
        except Exception as error:
            session.rollback()
            log.exception("could not store run %s", run_id)
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
        session.commit()
        session.refresh(run)
        return {"run_id": run.id, "status": "stored", "findings": len(report.findings), "cases": len(report.cases)}

    @app.put("/api/v1/runs/{run_id}/artifacts/{artifact_id}")
    async def put_artifact(
        run_id: str,
        artifact_id: str,
        request: Request,
        x_artifact_kind: str | None = Header(default=None),
        x_artifact_filename: str | None = Header(default=None),
        x_artifact_sha256: str | None = Header(default=None),
        x_step_key: str | None = Header(default=None),
        x_finding_key: str | None = Header(default=None),
        session: Session = Depends(get_session),
        project: Project = Depends(auth),
    ) -> dict[str, Any]:
        _check_id(run_id, "run_id")
        _check_id(artifact_id, "artifact_id")
        run = session.get(Run, run_id)
        if run is not None and run.project_id != project.id:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="run belongs to another project")
        existing = session.get(Artifact, (run_id, artifact_id))
        if existing is not None and existing.project_id != project.id:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="artifact belongs to another project")
        if run is None:
            # Artifacts may be uploaded before the final report. Keep a placeholder run so the foreign key holds;
            # PUT /runs/{run_id} later fills it in.
            run = Run(id=run_id, project_id=project.id)
            session.add(run)
            session.flush()
        content_length = request.headers.get("content-length")
        if content_length and content_length.isdigit() and int(content_length) > settings.max_artifact_bytes:
            raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="artifact too large")
        chunks: list[bytes] = []
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > settings.max_artifact_bytes:
                raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="artifact too large")
            chunks.append(chunk)
        data = b"".join(chunks)
        digest = hashlib.sha256(data).hexdigest()
        if x_artifact_sha256 and x_artifact_sha256.lower() != digest:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="sha256 does not match uploaded bytes")
        filename = (x_artifact_filename or artifact_id).replace("\\", "/").split("/")[-1][:255]
        kind = (x_artifact_kind or "screenshot")[:64]
        mime = (request.headers.get("content-type") or "application/octet-stream").split(";")[0].strip()[:120]
        key = f"projects/{project.id}/runs/{run_id}/{artifact_id}"
        try:
            object_store.put(key, data, mime)
        except Exception as error:
            log.exception("could not store artifact %s/%s", run_id, artifact_id)
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="artifact storage failed") from error
        row = existing
        if row is None:
            row = Artifact(run_id=run_id, artifact_id=artifact_id, project_id=project.id)
            session.add(row)
        row.kind = kind
        row.filename = filename
        row.mime = mime
        row.size = len(data)
        row.sha256 = digest
        row.storage_key = key
        row.uploaded = True
        row.step_key = x_step_key or row.step_key
        row.finding_key = x_finding_key or row.finding_key
        session.commit()
        return {"artifact_id": artifact_id, "run_id": run_id, "size": row.size, "sha256": row.sha256, "kind": row.kind, "url": _artifact_url(run_id, artifact_id)}

    @app.get("/api/v1/runs")
    def list_runs(
        session: Session = Depends(get_session),
        project: Project = Depends(auth),
        limit: int = 50,
        offset: int = 0,
        mode: str | None = None,
        status_filter: str | None = None,
    ) -> dict[str, Any]:
        query = select(Run).where(Run.project_id == project.id)
        if mode:
            query = query.where(Run.mode == mode)
        if status_filter:
            query = query.where(Run.status == status_filter)
        query = query.order_by(Run.uploaded_at.desc()).offset(max(0, offset)).limit(min(200, max(1, limit)))
        runs = session.execute(query).scalars().all()
        result = []
        for run in runs:
            findings = session.query(Finding).filter(Finding.run_id == run.id).count()
            cases = session.query(CaseResult).filter(CaseResult.run_id == run.id).count()
            result.append(_run_summary(run, findings, cases))
        return {"runs": result, "limit": limit, "offset": offset}

    @app.get("/api/v1/runs/{run_id}")
    def get_run(
        run_id: str,
        session: Session = Depends(get_session),
        project: Project = Depends(auth),
    ) -> dict[str, Any]:
        run = session.get(Run, run_id)
        if run is None or run.project_id != project.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found")
        steps = session.execute(select(Step).where(Step.run_id == run.id).order_by(Step.seq, Step.id)).scalars().all()
        assertions = session.execute(select(Assertion).where(Assertion.run_id == run.id).order_by(Assertion.step_seq, Assertion.id)).scalars().all()
        assertions_by_step: dict[tuple[str | None, int], list[dict[str, Any]]] = {}
        for item in assertions:
            assertions_by_step.setdefault((item.case_key, item.step_seq), []).append(
                {"kind": item.kind, "expected": item.expected.get("value"), "actual": item.actual.get("value"), "passed": item.passed, "message": item.message}
            )
        cases = session.execute(select(CaseResult).where(CaseResult.run_id == run.id).order_by(CaseResult.id)).scalars().all()
        findings = session.execute(select(Finding).where(Finding.run_id == run.id).order_by(Finding.id)).scalars().all()
        artifacts = session.execute(select(Artifact).where(Artifact.run_id == run.id).order_by(Artifact.created_at)).scalars().all()
        detail = _run_summary(run, len(findings), len(cases))
        detail.update(
            {
                "element_coverage": run.element_coverage,
                "cases": [
                    {
                        "case_key": case.case_key,
                        "name": case.name,
                        "status": case.status,
                        "summary": case.summary,
                        "started_at": case.started_at,
                        "ended_at": case.ended_at,
                        "duration_ms": case.duration_ms,
                        "data": case.data,
                    }
                    for case in cases
                ],
                "steps": [
                    {
                        "step_id": step.step_key,
                        "case_key": step.case_key,
                        "seq": step.seq,
                        "action": step.action,
                        "title": step.title,
                        "status": step.status,
                        "url": step.url,
                        "page_title": step.page_title,
                        "locator": step.locator,
                        "result": step.result,
                        "error": step.error,
                        "started_at": step.started_at,
                        "ended_at": step.ended_at,
                        "duration_ms": step.duration_ms,
                        "assertions": assertions_by_step.get((step.case_key, step.seq), []),
                    }
                    for step in steps
                ],
                "findings": [
                    {
                        "finding_id": finding.data.get("finding_id", finding.finding_key),
                        "title": finding.title,
                        "severity": finding.severity,
                        "confidence": finding.confidence,
                        "status": finding.status,
                        "url": finding.url,
                        "expected": finding.expected,
                        "actual": finding.actual,
                        "repro": finding.repro,
                        "created_at": finding.created_at,
                        "data": finding.data,
                    }
                    for finding in findings
                ],
                "artifacts": [
                    {**_decorate_artifact(artifact), "url": _artifact_url(run.id, artifact.artifact_id)}
                    for artifact in artifacts
                ],
            }
        )
        return detail

    @app.get("/api/v1/runs/{run_id}/artifacts/{artifact_id}")
    def get_artifact(
        run_id: str,
        artifact_id: str,
        session: Session = Depends(get_session),
        project: Project = Depends(auth),
    ) -> Response:
        row = session.get(Artifact, (run_id, artifact_id))
        if row is None or row.project_id != project.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="artifact not found")
        if not row.uploaded:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="artifact has not been uploaded")
        try:
            data = object_store.get(row.storage_key)
        except Exception as error:
            log.exception("could not read artifact %s/%s", run_id, artifact_id)
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="artifact storage failed") from error
        return Response(content=data, media_type=row.mime, headers={"Content-Disposition": f'inline; filename="{row.filename}"'})

    return app


def main() -> None:
    import uvicorn

    uvicorn.run(create_app(), host=os.environ.get("OPENSKYDIVE_BACKEND_HOST", "127.0.0.1"), port=int(os.environ.get("OPENSKYDIVE_BACKEND_PORT", "8080")))


if __name__ == "__main__":
    main()
