"""Request/response shapes accepted by the testing backend."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class TargetInfo(BaseModel):
    model_config = ConfigDict(extra="allow")
    url: str = ""
    browser: str = ""
    profile: str = ""


class AssertionReport(BaseModel):
    model_config = ConfigDict(extra="allow")
    kind: str = ""
    expected: Any = None
    actual: Any = None
    passed: bool = False
    message: str = ""


class StepReport(BaseModel):
    model_config = ConfigDict(extra="allow")
    step_id: str = ""
    case_key: str | None = None
    seq: int = 0
    action: str = ""
    title: str = ""
    status: str = "passed"
    url: str = ""
    page_title: str = ""
    locator: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)
    error: str = ""
    started_at: str | None = None
    ended_at: str | None = None
    duration_ms: int = 0
    assertions: list[AssertionReport] = Field(default_factory=list)


class CaseReport(BaseModel):
    model_config = ConfigDict(extra="allow")
    case_key: str
    name: str = ""
    status: str = "failed"
    summary: str = ""
    started_at: str | None = None
    ended_at: str | None = None
    duration_ms: int = 0
    data: dict[str, Any] = Field(default_factory=dict)


class FindingReport(BaseModel):
    model_config = ConfigDict(extra="allow")
    finding_id: str = ""
    title: str
    severity: str = "medium"
    confidence: float = 0.5
    status: str = "suspected"
    url: str = ""
    expected: str = ""
    actual: str = ""
    repro: list[Any] = Field(default_factory=list)
    created_at: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class ArtifactReport(BaseModel):
    model_config = ConfigDict(extra="allow")
    artifact_id: str
    kind: str = "screenshot"
    filename: str = ""
    mime: str = "application/octet-stream"
    size: int = 0
    sha256: str = ""
    step_key: str | None = None
    finding_key: str | None = None


class RunReport(BaseModel):
    model_config = ConfigDict(extra="allow")
    run_id: str | None = None
    project_id: str | None = None
    mode: Literal["cases", "explore", "mixed"] = "cases"
    name: str = ""
    charter: str = ""
    status: str = "completed"
    target: TargetInfo = Field(default_factory=TargetInfo)
    started_at: str | None = None
    ended_at: str | None = None
    client_version: str = ""
    model: str = ""
    summary: str = ""
    usage: dict[str, Any] = Field(default_factory=dict)
    coverage: list[Any] = Field(default_factory=list)
    element_coverage: list[Any] = Field(default_factory=list)
    cases: list[CaseReport] = Field(default_factory=list)
    steps: list[StepReport] = Field(default_factory=list)
    findings: list[FindingReport] = Field(default_factory=list)
    artifacts: list[ArtifactReport] = Field(default_factory=list)
