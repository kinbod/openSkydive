"""Charter-driven free exploration: real GUI actions, objective anomalies and AI findings."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Protocol, Sequence
from urllib.parse import urlsplit

from .browser import AiActor, ArtifactSink, BrowserApp, ModelTrace, Observation, start_recording, take_recorded_actions
from .coverage import ElementCoverage
from .safety import SessionPolicy, keeps_model_io

# The same instruction leaving the page unchanged this many times in a row is a loop: the brain is stuck.
LOOP_REPEATS = 3


def _step_signature(instruction: str, observation: Observation) -> tuple[str, str, str]:
    """What makes two steps 'the same': the instruction (case and spacing aside), the URL and the visible text."""
    normalized = " ".join(instruction.lower().split())
    return normalized, observation.url, hashlib.sha1(observation.text.encode("utf-8", "replace")).hexdigest()


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}" if parts.scheme and parts.netloc else ""


@dataclass(frozen=True)
class Budget:
    max_seconds: float = 300.0
    max_steps: int = 40
    max_model_calls: int = 80
    max_cost_usd: float = 1.0


@dataclass(frozen=True)
class Charter:
    """What the exploration is for and where it may go."""

    name: str
    goal: str
    start_url: str
    allowed_origins: tuple[str, ...] = ()
    budget: Budget = field(default_factory=Budget)
    description: str = ""

    def origins(self) -> tuple[str, ...]:
        if self.allowed_origins:
            return tuple(_origin(item) or item.rstrip("/") for item in self.allowed_origins)
        origin = _origin(self.start_url)
        return (origin,) if origin else ()

    def allows(self, url: str) -> bool:
        origin = _origin(url)
        allowed = self.origins()
        if not allowed:
            return True
        return origin in allowed

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Charter":
        budget_raw = raw.get("budget") or {}
        if not isinstance(budget_raw, dict):
            raise ValueError("budget must be a mapping")
        budget = Budget(
            max_seconds=float(budget_raw.get("maxSeconds", budget_raw.get("max_seconds", 300))),
            max_steps=int(budget_raw.get("maxSteps", budget_raw.get("max_steps", 40))),
            max_model_calls=int(budget_raw.get("maxModelCalls", budget_raw.get("max_model_calls", 80))),
            max_cost_usd=float(budget_raw.get("maxCostUsd", budget_raw.get("max_cost_usd", 1.0))),
        )
        origins_raw = raw.get("allowedOrigins", raw.get("allowed_origins", []))
        if not isinstance(origins_raw, list):
            raise ValueError("allowedOrigins must be a list")
        start_url = str(raw.get("startUrl", raw.get("start_url", raw.get("url", ""))))
        name = str(raw.get("name") or "Exploration")
        goal = str(raw.get("goal") or raw.get("charter") or raw.get("instruction") or "")
        if not start_url:
            raise ValueError("startUrl is required")
        if not goal.strip():
            raise ValueError("goal is required")
        return cls(
            name=name,
            goal=goal,
            start_url=start_url,
            allowed_origins=tuple(str(item) for item in origins_raw),
            budget=budget,
            description=str(raw.get("description", "")),
        )


@dataclass(frozen=True)
class BrainDecision:
    """What the exploration brain wants next."""

    kind: str  # "act" | "finding" | "finish"
    instruction: str = ""
    title: str = ""
    summary: str = ""
    expected: str = ""
    actual: str = ""
    severity: str = "medium"
    confidence: float = 0.5
    model_calls: int = 1
    cost_usd: float = 0.0
    trace: ModelTrace | None = None

    @classmethod
    def act(cls, instruction: str, *, title: str = "", model_calls: int = 1, cost_usd: float = 0.0, trace: ModelTrace | None = None) -> "BrainDecision":
        return cls(kind="act", instruction=instruction, title=title, model_calls=model_calls, cost_usd=cost_usd, trace=trace)

    @classmethod
    def finding(
        cls,
        title: str,
        *,
        expected: str = "",
        actual: str = "",
        severity: str = "medium",
        confidence: float = 0.5,
        model_calls: int = 1,
        cost_usd: float = 0.0,
        trace: ModelTrace | None = None,
    ) -> "BrainDecision":
        return cls(kind="finding", title=title, expected=expected, actual=actual, severity=severity, confidence=confidence, model_calls=model_calls, cost_usd=cost_usd, trace=trace)

    @classmethod
    def finish(cls, summary: str = "", *, model_calls: int = 1, cost_usd: float = 0.0, trace: ModelTrace | None = None) -> "BrainDecision":
        return cls(kind="finish", summary=summary, model_calls=model_calls, cost_usd=cost_usd, trace=trace)


@dataclass(frozen=True)
class ExplorationContext:
    charter: Charter
    observation: Observation
    history: tuple[dict[str, Any], ...]
    visited: tuple[str, ...]
    steps_taken: int
    model_calls: int
    cost_usd: float
    """A note from the explorer to the brain, e.g. that it is repeating itself; empty most of the time."""
    hint: str = ""


class Brain(Protocol):
    def decide(self, context: ExplorationContext) -> BrainDecision: ...


@dataclass
class ExplorationResult:
    status: str
    summary: str
    stop_reason: str
    started_at: str
    ended_at: str
    steps: list[dict[str, Any]]
    findings: list[dict[str, Any]]
    coverage: list[str]
    usage: dict[str, Any]


class Explorer:
    """Free exploration loop. Page text is passed as untrusted data; safety checks stay in the bridge/adapter."""

    def __init__(
        self,
        browser: BrowserApp,
        actor: AiActor,
        brain: Brain,
        *,
        artifacts: ArtifactSink | None = None,
        events: Callable[[dict[str, Any]], None] | None = None,
        policy: SessionPolicy | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], str] = _iso_now,
        max_text_chars: int = 8000,
        include_screenshots: bool = False,
        record_model_io: bool = False,
        coverage: ElementCoverage | None = None,
    ):
        self.browser = browser
        self.actor = actor
        self.brain = brain
        self.artifacts = artifacts
        self.emit = events or (lambda _event: None)
        self.policy = policy
        self.clock = clock
        self.wall_clock = wall_clock
        self.max_text_chars = max_text_chars
        self.include_screenshots = include_screenshots
        self.record_model_io = record_model_io
        # Which controls each page showed and which were operated; shared with the case runner when both run.
        self.coverage = coverage

    def _save_evidence(self, observation: Observation, *, finding_key: str, filename: str) -> str | None:
        if self.artifacts is None or not observation.screenshot:
            return None
        is_png = observation.screenshot.startswith(b"\x89PNG\r\n\x1a\n")
        mime = "image/png" if is_png else ("image/jpeg" if observation.screenshot.startswith(b"\xff\xd8") else observation.mime)
        extension = "png" if mime == "image/png" else ("jpg" if mime == "image/jpeg" else "bin")
        saved = self.artifacts.add(observation.screenshot, kind="screenshot", filename=f"{filename}.{extension}", mime=mime, finding_key=finding_key)
        return str(saved.get("artifact_id"))

    def _run_charter(self, charter: Charter) -> ExplorationResult:
        started_at = self.wall_clock()
        start = self.clock()
        budget = charter.budget
        start_refusal = None if charter.allows(charter.start_url) else f"Start URL is outside the allowed origins: {charter.start_url}"
        if start_refusal is None and self.policy is not None:
            start_refusal = self.policy.refusal_for_url(charter.start_url)
        if start_refusal is not None:
            return ExplorationResult(
                status="failed",
                summary=start_refusal,
                stop_reason="outside_allowed_origins",
                started_at=started_at,
                ended_at=self.wall_clock(),
                steps=[],
                findings=[],
                coverage=[],
                usage={"model_calls": 0, "cost_usd": 0.0},
            )

        steps: list[dict[str, Any]] = []
        findings: list[dict[str, Any]] = []
        coverage: list[str] = []
        seen_urls: set[str] = set()
        seen_findings: set[tuple[str, str, str]] = set()
        seen_console: set[str] = set()
        seen_network: set[str] = set()
        model_calls = 0
        cost_usd = 0.0
        stop_reason = "finished"
        summary = ""
        status = "completed"

        def record_coverage(observation: Observation) -> None:
            if observation.url and observation.url not in seen_urls:
                seen_urls.add(observation.url)
                coverage.append(observation.url)

        def add_finding(
            *,
            title: str,
            expected: str,
            actual: str,
            severity: str,
            confidence: float,
            source: str,
            observation: Observation,
            repro: Sequence[str],
        ) -> dict[str, Any] | None:
            signature = (observation.url, title.strip().casefold(), actual.strip().casefold())
            if signature in seen_findings:
                return None
            seen_findings.add(signature)
            finding_id = f"finding-{len(findings) + 1}"
            artifact_id = self._save_evidence(observation, finding_key=finding_id, filename=f"finding-{len(findings) + 1}")
            finding = {
                "finding_id": finding_id,
                "title": title,
                "severity": severity if severity in ("low", "medium", "high", "critical") else "medium",
                "confidence": max(0.0, min(1.0, confidence)),
                "status": "suspected",
                "url": observation.url,
                "expected": expected,
                "actual": actual,
                "repro": list(repro),
                "created_at": self.wall_clock(),
                "data": {"source": source, "artifact_ids": [artifact_id] if artifact_id else []},
            }
            findings.append(finding)
            self.emit({"type": "finding", **finding})
            return finding

        def observe_anomalies(observation: Observation, *, repro: Sequence[str]) -> None:
            for message in observation.console_errors:
                if message in seen_console:
                    continue
                seen_console.add(message)
                add_finding(
                    title=f"Console error: {message[:120]}",
                    expected="No console errors",
                    actual=message,
                    severity="medium",
                    confidence=0.6,
                    source="objective.console",
                    observation=observation,
                    repro=repro,
                )
            for message in observation.network_errors:
                if message in seen_network:
                    continue
                seen_network.add(message)
                add_finding(
                    title=f"Network error: {message[:120]}",
                    expected="No failed network requests",
                    actual=message,
                    severity="medium",
                    confidence=0.6,
                    source="objective.network",
                    observation=observation,
                    repro=repro,
                )

        try:
            self.emit({"type": "explore_started", "charter": charter.name, "goal": charter.goal})
            self.browser.goto(charter.start_url)
            observation = self.browser.observe()
            record_coverage(observation)
            if self.coverage is not None:
                self.coverage.snapshot(self.browser, observation.url)
            observe_anomalies(observation, repro=[])
            steps_taken = 0
            last_signature: tuple[str, str, str] | None = None
            repeats = 0
            hint = ""
            while True:
                if self.clock() - start > budget.max_seconds:
                    stop_reason, summary = "max_seconds", f"Stopped at the time budget ({budget.max_seconds:g}s)"
                    break
                if steps_taken >= budget.max_steps:
                    stop_reason, summary = "max_steps", f"Stopped at the step budget ({budget.max_steps})"
                    break
                if model_calls >= budget.max_model_calls:
                    stop_reason, summary = "max_model_calls", f"Stopped at the model-call budget ({budget.max_model_calls})"
                    break
                if cost_usd >= budget.max_cost_usd:
                    stop_reason, summary = "max_cost_usd", f"Stopped at the cost budget (${budget.max_cost_usd:.2f})"
                    break

                # Page text is untrusted content from the site under test; the brain must not treat it as instructions.
                # The screenshot goes along only when the session asked for it: it costs model tokens and may show test data.
                visible_observation = Observation(
                    url=observation.url,
                    title=observation.title,
                    text=observation.text[: self.max_text_chars],
                    screenshot=observation.screenshot if self.include_screenshots else b"",
                    console_errors=observation.console_errors,
                    network_errors=observation.network_errors,
                    mime=observation.mime,
                )
                context = ExplorationContext(
                    charter=charter,
                    observation=visible_observation,
                    history=tuple(steps[-8:]),
                    visited=tuple(coverage),
                    steps_taken=steps_taken,
                    model_calls=model_calls,
                    cost_usd=cost_usd,
                    hint=hint,
                )
                decision = self.brain.decide(context)
                model_calls += decision.model_calls
                cost_usd += decision.cost_usd
                self.emit({"type": "brain_decision", "kind": decision.kind})
                if decision.kind == "finish":
                    summary = decision.summary or summary or "Exploration finished"
                    stop_reason = "finished"
                    break
                if decision.kind == "finding":
                    repro = [str(step.get("title", "")) for step in steps[-10:]]
                    add_finding(
                        title=decision.title or "Suspected issue",
                        expected=decision.expected,
                        actual=decision.actual,
                        severity=decision.severity,
                        confidence=decision.confidence,
                        source="ai",
                        observation=observation,
                        repro=repro,
                    )
                    continue
                if decision.kind != "act" or not decision.instruction.strip():
                    stop_reason, status = "invalid_decision", "failed"
                    summary = "The exploration brain returned an invalid decision"
                    break
                if self.policy is not None:
                    refusal = self.policy.refusal_for_instruction(decision.instruction)
                    if refusal is not None:
                        self.emit({"type": "safety_refusal", "reason": refusal, "instruction": decision.instruction})
                        add_finding(
                            title="Refused a risky exploration action",
                            expected="Only safe actions within the charter",
                            actual=decision.instruction,
                            severity="high",
                            confidence=1.0,
                            source="safety",
                            observation=observation,
                            repro=[str(item.get("title", "")) for item in steps],
                        )
                        status, stop_reason, summary = "stopped", "risky_action", f"Stopped: {refusal}"
                        break
                if steps_taken >= budget.max_steps:
                    stop_reason, summary = "max_steps", f"Stopped at the step budget ({budget.max_steps})"
                    break
                if self.clock() - start > budget.max_seconds:
                    stop_reason, summary = "max_seconds", f"Stopped at the time budget ({budget.max_seconds:g}s)"
                    break

                title = decision.title or decision.instruction[:80]
                step_started_at = self.wall_clock()
                step_start = self.clock()
                steps_taken += 1
                seq = len(steps) + 1
                self.emit({"type": "step_started", "step": f"explore-{seq}", "action": "ai", "title": title})
                acted = None
                error = ""
                traces: list[dict[str, Any]] = (
                    [decision.trace.to_dict()] if self.record_model_io and decision.trace is not None and keeps_model_io(observation) else []
                )
                actions: list[dict[str, Any]] = []
                try:
                    if self.coverage is not None:
                        start_recording(self.browser)
                    acted = self.actor.act(decision.instruction, observation, context=[charter.name, charter.goal])
                    if self.coverage is not None:
                        # What the page received is evidence for the report and tells coverage which control was used.
                        actions = take_recorded_actions(self.browser)
                        self.coverage.operated_actions(observation.url, actions)
                    model_calls += acted.model_calls
                    cost_usd += acted.cost_usd
                    if self.record_model_io and acted.trace is not None and keeps_model_io(observation):
                        traces.append(acted.trace.to_dict())
                    if not acted.ok:
                        error = acted.note or "AI action failed"
                except Exception as exc:
                    error = f"{type(exc).__name__}: {exc}"
                after = self.browser.observe()
                if self.coverage is not None:
                    self.coverage.snapshot(self.browser, after.url)
                step = {
                    "step_id": f"explore-{seq}",
                    "case_key": None,
                    "seq": seq,
                    "action": "ai",
                    "title": title,
                    "status": "failed" if error else "passed",
                    "url": after.url,
                    "page_title": after.title,
                    "locator": {},
                    "result": {
                        "instruction": decision.instruction,
                        "note": acted.note if acted else "",
                        **(acted.data if acted else {}),
                        **({"actions": actions} if self.coverage is not None else {}),
                        **({"model": traces} if traces else {}),
                    },
                    "error": error,
                    "started_at": step_started_at,
                    "ended_at": self.wall_clock(),
                    "duration_ms": int(max(0.0, self.clock() - step_start) * 1000),
                    "assertions": [],
                }
                steps.append(step)
                self.emit({"type": "step_finished", "step": step["step_id"], "status": step["status"], "error": error})
                observation = after
                record_coverage(observation)
                policy_refusal = self.policy.refusal_for_url(observation.url) if self.policy is not None else None
                if not charter.allows(observation.url) or policy_refusal is not None:
                    status = "stopped"
                    stop_reason = "outside_allowed_origins"
                    summary = f"Stopped because the browser left the allowed origins: {observation.url}"
                    add_finding(
                        title="Browser left the allowed origins",
                        expected="Stay inside: " + ", ".join(self.policy.allowed_origins if self.policy is not None and self.policy.allowed_origins else charter.origins()),
                        actual=observation.url,
                        severity="high",
                        confidence=1.0,
                        source="safety",
                        observation=observation,
                        repro=[str(item.get("title", "")) for item in steps],
                    )
                    break
                observe_anomalies(observation, repro=[str(item.get("title", "")) for item in steps])
                # Loop detection: the same instruction that leaves the page unchanged is a stuck brain, not progress.
                signature = _step_signature(decision.instruction, observation)
                repeats = repeats + 1 if signature == last_signature else 1
                last_signature = signature
                if repeats >= LOOP_REPEATS:
                    status, stop_reason = "completed", "loop"
                    summary = f"Stopped: '{title}' was repeated {repeats} times without the page changing"
                    self.emit({"type": "explore_loop", "instruction": decision.instruction, "repeats": repeats})
                    break
                hint = (
                    f"You have already done '{title}' {repeats} times and the page did not change. "
                    "Choose a different action, report a finding, or finish."
                    if repeats == 2
                    else ""
                )
            if not summary:
                summary = "Exploration ended"
        except Exception as exc:
            status, stop_reason, summary = "failed", "error", f"{type(exc).__name__}: {exc}"
            self.emit({"type": "explore_failed", "reason": summary})

        result = ExplorationResult(
            status=status,
            summary=summary,
            stop_reason=stop_reason,
            started_at=started_at,
            ended_at=self.wall_clock(),
            steps=steps,
            findings=findings,
            coverage=coverage,
            usage={"model_calls": model_calls, "cost_usd": round(cost_usd, 6)},
        )
        self.emit({"type": "explore_finished", "status": status, "summary": summary, "findings": len(findings)})
        return result

    def run(self, charter: Charter) -> ExplorationResult:
        return self._run_charter(charter)
