"""Runs configured YAML test cases against a real-GUI browser adapter."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urljoin, urlsplit

from .browser import AiActor, ArtifactSink, BrowserApp, ElementMatch, Observation, recording_state, start_recording, take_recorded_actions
from .case_model import Check, Locator, Step, TestCase, substitute
from .coverage import ElementCoverage
from .locators import LocatorError, resolve_target
from .safety import SessionPolicy, keeps_model_io


@dataclass
class StepOutcome:
    report: dict[str, Any]
    assertions: list[dict[str, Any]] = field(default_factory=list)
    usage_calls: int = 0
    usage_cost_usd: float = 0.0


@dataclass
class CaseOutcome:
    report: dict[str, Any]
    steps: list[dict[str, Any]]
    usage_calls: int = 0
    usage_cost_usd: float = 0.0


class StepFailed(Exception):
    pass


WAIT_POLL_SECONDS = 0.25
DEFAULT_WAIT_TIMEOUT = 10.0


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _png_mime(data: bytes) -> tuple[str, str]:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", "png"
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg", "jpg"
    return "application/octet-stream", "bin"


def _substitute_step(step: Step, variables: Mapping[str, str]) -> Step:
    data = substitute(step.to_dict(), variables)
    # Step ids were validated already; keep the original index-independent id.
    data["id"] = step.id
    return Step.from_dict(data, 1, "step")


def _page_text(browser: BrowserApp) -> str:
    """The rendered text, when this adapter can read it; adapters that cannot answer nothing."""
    read = getattr(browser, "page_text", None)
    if not callable(read):
        return ""
    try:
        return str(read() or "")
    except Exception:
        return ""


def _match_text(actual: str, expected: str, *, exact: bool) -> bool:
    if exact:
        return actual.strip() == expected.strip()
    # A page can show the same words in another case, because CSS upper-cases a label: the author means the words.
    return expected.casefold() in actual.casefold()


def _check_url_or_title(kind: str, expected: Any, actual: str) -> tuple[bool, str]:
    spec = expected if isinstance(expected, Mapping) else {"equals": expected}
    if "contains" in spec:
        ok = str(spec["contains"]) in actual
    elif "regex" in spec:
        ok = re.search(str(spec["regex"]), actual) is not None
    else:
        ok = actual == str(spec.get("equals", expected))
    return ok, f"{kind}: expected {expected!r}, got {actual!r}"


def _url_matches(expected: Any, actual: str) -> bool:
    return _check_url_or_title("url", expected, actual)[0]


def _observation_text(browser: BrowserApp) -> str:
    """What the page shows, tree first and the rendered document after: the tree leaves some visible words out."""
    try:
        tree = browser.observe().text
    except Exception:
        tree = ""
    return f"{tree}\n{_page_text(browser)}"


def _unmet_conditions(browser: BrowserApp, until: Mapping[str, Any]) -> list[str]:
    """The wait conditions that do not hold yet, in the order they were written."""
    unmet: list[str] = []
    if "url" in until and not _url_matches(until["url"], browser.state().url):
        unmet.append("url")
    if "text" in until and not _match_text(_observation_text(browser), str(until["text"]), exact=False):
        unmet.append("text")
    if "selector" in until and browser.find_selector(str(until["selector"])) is None:
        unmet.append("selector")
    return unmet


def _wait_until(browser: BrowserApp, until: Mapping[str, Any], timeout: float, clock: Callable[[], float]) -> float:
    """Poll the browser until every condition holds. Raises StepFailed when the time runs out."""
    started = clock()
    while True:
        unmet = _unmet_conditions(browser, until)
        if not unmet:
            return clock() - started
        if clock() - started >= timeout:
            raise StepFailed(f"wait timed out after {timeout:g}s; still waiting for {', '.join(unmet)}")
        browser.wait(WAIT_POLL_SECONDS)



def _learned_from_actions(actions: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    """A single click the page received, as a locator chain a person can keep in the case.

    Anything more (typing, keys, a second click) is not one deterministic action, so nothing is offered.
    """
    if len(actions) != 1:
        return None
    click = actions[0]
    if click.get("kind") != "click" or not click.get("selector"):
        return None
    fallback: list[dict[str, Any]] = []
    if click.get("role") and click.get("name"):
        fallback.append({"role": click["role"], "name": click["name"]})
    if click.get("name"):
        fallback.append({"text": click["name"]})
    return {"target": {"selector": click["selector"], "fallback": fallback}}


class CaseRunner:
    """Executes one configured test case, emitting step/assertion evidence and report fragments."""

    def __init__(
        self,
        browser: BrowserApp,
        *,
        actor: AiActor | None = None,
        judge: Any | None = None,
        healer: Any | None = None,
        artifacts: ArtifactSink | None = None,
        events: Callable[[dict[str, Any]], None] | None = None,
        policy: SessionPolicy | None = None,
        record_model_io: bool = False,
        coverage: ElementCoverage | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], str] = _iso_now,
    ):
        self.browser = browser
        self.actor = actor
        # A judge that can see the screenshot; without one, aiVisual checks fall back to the actor's text-only judgement.
        self.judge = judge
        # Asked for a replacement target when a step's target is missing; the answer goes into the report only.
        self.healer = healer
        # Keep what each model call was asked and answered in the step's result; off unless the session asks for it.
        self.record_model_io = record_model_io
        # Which controls each page showed and which were operated; shared with the explorer when both run.
        self.coverage = coverage
        self._traces: list[dict[str, Any]] = []
        self.artifacts = artifacts
        self.emit = events or (lambda _event: None)
        self.policy = policy
        self.clock = clock
        self.wall_clock = wall_clock

    def _save_screenshot(self, observation: Observation, *, step_key: str, filename: str, finding_key: str | None = None) -> dict[str, Any] | None:
        if self.artifacts is None or not observation.screenshot:
            return None
        mime, extension = _png_mime(observation.screenshot)
        if mime == "application/octet-stream":
            extension = "img"
        return self.artifacts.add(
            observation.screenshot,
            kind="screenshot",
            filename=f"{filename}.{extension}",
            mime=mime,
            step_key=step_key,
            finding_key=finding_key,
        )

    def _evaluate_checks(self, checks: Sequence[Check], observation: Observation, *, step_key: str) -> tuple[list[dict[str, Any]], int, float]:
        results: list[dict[str, Any]] = []
        calls = 0
        cost = 0.0
        for check in checks:
            kind = "visibleText" if check.kind == "textVisible" else check.kind
            if kind in ("url", "title"):
                actual = observation.url if kind == "url" else observation.title
                passed, message = _check_url_or_title(kind, check.value, actual)
                expected = check.value
                actual_out: Any = actual
            elif kind == "visibleText":
                passed = _match_text(observation.text, str(check.value), exact=check.exact)
                expected = check.value
                found_in = "tree"
                if not passed:
                    # The tree is what the model reads, but it leaves some visible words out; the page itself is
                    # the last word on what a person can see.
                    rendered = _page_text(self.browser)
                    if rendered and _match_text(rendered, str(check.value), exact=check.exact):
                        passed, found_in = True, "page text"
                actual_out = f"text{' (exact)' if check.exact else ''} present in {found_in}" if passed else "text not found"
                message = f"visibleText: expected {check.value!r}, {'found in the ' + found_in if passed else 'not found'}"
            elif kind == "elementVisible":
                try:
                    resolved = resolve_target(check.locator, self.browser)  # type: ignore[arg-type]
                    passed = True
                    actual_out = resolved.trace()
                    message = f"elementVisible: found {resolved.used.describe()}"
                except LocatorError as error:
                    passed = False
                    actual_out = {"attempts": error.attempts}
                    message = str(error)
                expected = check.locator.describe() if check.locator else ""
            elif kind == "elementValue":
                try:
                    resolved = resolve_target(check.locator, self.browser)  # type: ignore[arg-type]
                    value = self.browser.read_value(resolved.match)
                    passed = _match_text(value, str(check.value), exact=check.exact)
                    actual_out = value
                    message = f"elementValue: expected {check.value!r}, got {value!r}"
                except LocatorError as error:
                    passed = False
                    actual_out = {"attempts": error.attempts}
                    message = str(error)
                expected = check.value
            elif kind == "aiVisual":
                judge = self.judge if self.judge is not None else self.actor
                if judge is None:
                    passed = False
                    actual_out = "no AI actor configured"
                    message = "aiVisual: no AI actor configured"
                    expected = check.value
                else:
                    judged = judge.judge(str(check.value), observation)
                    calls += judged.model_calls
                    cost += judged.cost_usd
                    if judged.trace is not None and keeps_model_io(observation):
                        self._traces.append(judged.trace.to_dict())
                    passed = judged.passed
                    actual_out = judged.reason
                    expected = check.value
                    message = f"aiVisual ({'screenshot' if judged.visual else 'text only'}): {judged.reason}" if judged.reason else "aiVisual check"
            else:  # pragma: no cover - validation rejects unknown kinds
                passed = False
                actual_out = None
                expected = None
                message = f"unknown check {kind}"
            assertion = {"kind": kind, "expected": expected, "actual": actual_out, "passed": passed, "message": message}
            results.append(assertion)
            self.emit({"type": "assertion", "step": step_key, **assertion})
        return results, calls, cost

    def _locate(self, target: Any, browser: BrowserApp):
        """Resolve a step's target and, when coverage is tracked, note that this control is about to be operated."""
        resolved = resolve_target(target, browser)
        if self.coverage is not None:
            self.coverage.operated(browser.state().url, resolved.match.selector)
        return resolved

    def _perform(self, step: Step, case: TestCase, *, variables: Mapping[str, str]) -> tuple[StepOutcome, dict[str, Any]]:
        """Run one resolved step. Returns the outcome and a small info dict for report context."""
        browser = self.browser
        assertions: list[dict[str, Any]] = []
        info: dict[str, Any] = {}
        calls = 0
        cost = 0.0
        result: dict[str, Any] = {}
        self._traces = []
        started = self.wall_clock()
        start_monotonic = self.clock()
        self.emit({"type": "step_started", "case": case.id, "step": step.id, "action": step.action, "title": step.title})

        def outcome(status: str, *, error: str = "", assertions_done: list[dict[str, Any]] | None = None, usage_calls: int = 0, usage_cost: float = 0.0) -> StepOutcome:
            if self.record_model_io and self._traces:
                result["model"] = list(self._traces)
            state = browser.state()
            if self.coverage is not None:
                self.coverage.snapshot(browser, state.url)
            final_status = status
            final_error = error
            if status == "passed" and self.policy is not None:
                refusal = self.policy.refusal_for_url(state.url)
                if refusal is not None:
                    final_status = "failed"
                    final_error = f"Not run: browser left the allowed origins: {refusal}"
            report = {
                "step_id": f"{case.id}-{step.id}",
                "case_key": case.id,
                "seq": info.get("seq", 0),
                "action": step.action,
                "title": step.title,
                "status": final_status,
                "url": state.url,
                "page_title": state.title,
                "locator": step.target.to_dict() if step.target is not None else {},
                "result": result,
                "error": final_error,
                "started_at": started,
                "ended_at": self.wall_clock(),
                "duration_ms": int(max(0.0, self.clock() - start_monotonic) * 1000),
                "assertions": assertions_done if assertions_done is not None else assertions,
            }
            self.emit({"type": "step_finished", "case": case.id, "step": step.id, "status": final_status, "error": final_error})
            return StepOutcome(report=report, assertions=report["assertions"], usage_calls=usage_calls, usage_cost_usd=usage_cost)

        try:
            if self.policy is not None:
                refusal = self.policy.refusal_for_step(step, case)
                if refusal is not None:
                    raise StepFailed(f"Not run: {refusal}")
            if step.action == "goto":
                assert step.url is not None
                target_url = urljoin(case.base_url, step.url) if not urlsplit(step.url).scheme else step.url
                if self.policy is not None:
                    refusal = self.policy.refusal_for_url(target_url)
                    if refusal is not None:
                        raise StepFailed(f"Not run: {refusal}")
                result["url"] = target_url
                browser.goto(target_url)
            elif step.action == "wait":
                until = step.params.get("until")
                if until:
                    timeout = step.timeout if step.timeout is not None else DEFAULT_WAIT_TIMEOUT
                    result["until"] = dict(until)
                    result["waited_ms"] = int(_wait_until(browser, until, timeout, self.clock) * 1000)
                else:
                    seconds = float(step.params.get("seconds", 0))
                    result["seconds"] = seconds
                    browser.wait(seconds)
            elif step.action == "refresh":
                browser.refresh()
            elif step.action == "click":
                assert step.target is not None
                resolved = self._locate(step.target, browser)
                result["locator"] = resolved.trace()
                browser.click(resolved.match)
            elif step.action == "type":
                assert step.text is not None
                if step.target is not None:
                    resolved = self._locate(step.target, browser)
                    result["locator"] = resolved.trace()
                    type_into = getattr(browser, "type_into", None)
                    if callable(type_into):
                        type_into(resolved.match, step.text)
                    else:
                        browser.click(resolved.match)
                        browser.type_text(step.text)
                else:
                    browser.type_text(step.text)
                # Never put typed text (it may be a password or token) in the report.
                result["typed_length"] = len(step.text)
            elif step.action == "press":
                assert step.key is not None
                result["key"] = step.key
                browser.press(step.key)
            elif step.action == "scroll":
                browser.scroll(str(step.params.get("direction", "down")), int(step.params.get("amount", 500)))
            elif step.action == "select":
                assert step.target is not None
                resolved = self._locate(step.target, browser)
                result["locator"] = resolved.trace()
                value = str(step.params["value"])
                browser.select(resolved.match, value)
                result["value"] = value
            elif step.action == "upload":
                assert step.target is not None
                resolved = self._locate(step.target, browser)
                result["locator"] = resolved.trace()
                browser.upload(resolved.match, str(step.params["path"]))
            elif step.action == "download":
                assert step.target is not None
                resolved = self._locate(step.target, browser)
                result["locator"] = resolved.trace()
                save_as = step.params.get("saveAs")
                downloaded = browser.download(resolved.match, str(save_as) if save_as is not None else None)
                if downloaded is not None:
                    result["saved"] = str(downloaded)
            elif step.action == "ai":
                assert step.instruction is not None
                if self.policy is not None:
                    refusal = self.policy.refusal_for_instruction(step.instruction)
                    if refusal is not None:
                        raise StepFailed(f"Not run: {refusal}")
                replay: dict[str, Any] | None = None
                replay_error: str | None = None
                if step.learned is not None:
                    # A target kept from a passed run is tried first: the same click, no model call. The instruction's
                    # safety check above applies to it exactly as to the model-driven path. Only a failed lookup falls
                    # back to the model; a click that was dispatched and then failed is a real step failure.
                    try:
                        resolved = self._locate(step.learned.target, browser)
                    except Exception as error:  # not on the page any more: the model gets its turn
                        replay_error = str(error)
                    else:
                        browser.click(resolved.match)
                        replay = {"ok": True, "replayed": True, "locator": resolved.trace()}
                if replay is not None:
                    result["ai"] = replay
                else:
                    if self.actor is None:
                        raise StepFailed("no AI actor configured for an ai step")
                    observation = browser.observe()
                    start_recording(browser)
                    acted = self.actor.act(step.instruction, observation, context=[case.name, case.description])
                    actions = take_recorded_actions(browser)
                    # An empty list reads as "the agent did nothing", which is usually untrue: when the page
                    # can say why it saw nothing, the report says it, so the channel is named instead of the actor blamed.
                    recorder = recording_state(browser) if not actions else {}
                    if self.coverage is not None:
                        self.coverage.operated_actions(observation.url, actions)
                    calls += acted.model_calls
                    cost += acted.cost_usd
                    if acted.trace is not None and keeps_model_io(observation):
                        self._traces.append(acted.trace.to_dict())
                    # What the page received during the step is evidence; a passed step also teaches a target to keep.
                    result["ai"] = {
                        "ok": acted.ok,
                        "note": acted.note,
                        **acted.data,
                        "replayed": False,
                        **({"replay_error": replay_error} if replay_error is not None else {}),
                        "actions": actions,
                        **({"recorder": recorder} if recorder else {}),
                        "learned": _learned_from_actions(actions) if acted.ok else None,
                    }
                    if not acted.ok:
                        raise StepFailed(acted.note or "AI step failed")
            elif step.action == "assert":
                observation = browser.observe()
                assertions, check_calls, check_cost = self._evaluate_checks(step.checks, observation, step_key=step.id)
                calls += check_calls
                cost += check_cost
                result["checks"] = len(assertions)
                failed = [item for item in assertions if not item["passed"]]
                if failed:
                    raise StepFailed("; ".join(item["message"] for item in failed))
            elif step.action == "fixture":
                browser.fixture(str(step.params["name"]))
            else:  # pragma: no cover
                raise StepFailed(f"unsupported action {step.action}")
        except (StepFailed, LocatorError) as error:
            error_text = str(error)
            if isinstance(error, LocatorError):
                result["locator"] = {"matched": None, "attempts": error.attempts}
                result["target_missing"] = True
            return outcome("failed", error=error_text, usage_calls=calls, usage_cost=cost)
        except Exception as error:
            return outcome("failed", error=f"{type(error).__name__}: {error}", usage_calls=calls, usage_cost=cost)
        return outcome("passed", usage_calls=calls, usage_cost=cost)

    def _run_with_retries(self, step: Step, case: TestCase, *, variables: Mapping[str, str]) -> StepOutcome:
        """Run a step again after a failure, up to its `retries`. A pass on a later attempt is reported as flaky."""
        attempts = 0
        while True:
            attempts += 1
            outcome = self._perform(step, case, variables=variables)
            outcome.report["attempts"] = attempts
            outcome.report["flaky"] = outcome.report["status"] != "failed" and attempts > 1
            if outcome.report["status"] != "failed" or attempts > step.retries:
                if outcome.report["status"] == "failed" and outcome.report["result"].get("target_missing"):
                    self._suggest_heal(step, outcome)
                return outcome
            self.emit({"type": "step_retry", "case": case.id, "step": step.id, "attempt": attempts + 1, "error": outcome.report["error"]})

    def _suggest_heal(self, step: Step, outcome: StepOutcome) -> None:
        """After the last retry, ask once what the missing target may have become. The answer is recorded, never run."""
        suggest = getattr(self.healer, "suggest_locator", None)
        lister = getattr(self.browser, "list_interactive_elements", None)
        if not callable(suggest) or not callable(lister):
            return
        result = outcome.report["result"]
        looked_for = step.target.describe() if step.target is not None else ""
        try:
            observation = self.browser.observe()
            suggestion = suggest(
                {
                    "action": step.action,
                    "title": step.title,
                    "target": looked_for,
                    "url": observation.url,
                },
                observation,
                lister(),
            )
        except Exception as error:
            result["heal"] = {"found": False, "looked_for": looked_for, "reason": f"{type(error).__name__}: {error}"}
            return
        result["heal"] = {
            "found": bool(suggestion.found),
            "looked_for": looked_for,
            "suggested": suggestion.locator,
            "reason": suggestion.reason,
        }
        if self.record_model_io and suggestion.trace is not None and keeps_model_io(observation):
            result.setdefault("model", []).append(suggestion.trace.to_dict())
        outcome.usage_calls += int(suggestion.model_calls)
        outcome.usage_cost_usd = round(outcome.usage_cost_usd + float(suggestion.cost_usd), 6)

    def run(self, case: TestCase, *, variables: Mapping[str, str] | None = None, seq_start: int = 0) -> CaseOutcome:
        merged = {**{key: str(value) for key, value in case.variables.items()}, **{key: str(value) for key, value in (variables or {}).items()}}
        # Validate placeholders before touching the browser.
        replaced_setup = [_substitute_step(step, merged) for step in case.setup]
        replaced_steps = [_substitute_step(step, merged) for step in case.steps]
        replaced_teardown = [_substitute_step(step, merged) for step in case.teardown]

        started = self.wall_clock()
        started_monotonic = self.clock()
        steps_out: list[dict[str, Any]] = []
        total_calls = 0
        total_cost = 0.0
        failed = False
        failure_summary = ""
        seq = seq_start
        self.emit({"type": "case_started", "case": case.id, "name": case.name})

        def timed_out(phase: str) -> bool:
            nonlocal failed, failure_summary
            if self.clock() - started_monotonic <= case.timeout:
                return False
            failed = True
            failure_summary = failure_summary or f"case timed out after {case.timeout:g}s ({phase})"
            self.emit({"type": "case_timeout", "case": case.id, "phase": phase})
            return True

        def run_group(group: list[Step], *, phase: str, stop_on_failure: bool) -> bool:
            nonlocal seq, total_calls, total_cost, failed, failure_summary
            group_ok = True
            for step in group:
                if timed_out(phase):
                    return False
                seq += 1
                runner = self._run_with_retries(step, case, variables=merged)
                runner.report["seq"] = seq
                total_calls += runner.usage_calls
                total_cost += runner.usage_cost_usd
                steps_out.append(runner.report)
                if runner.report["status"] == "failed":
                    if not step.optional:
                        failed = True
                        group_ok = False
                        failure_summary = failure_summary or runner.report["error"]
                    key = f"{case.id}-{step.id}"
                    try:
                        observation = self.browser.observe()
                        saved = self._save_screenshot(observation, step_key=key, filename=f"{key}-fail")
                        if saved is not None:
                            runner.report["result"]["screenshot"] = saved["artifact_id"]
                    except Exception:
                        pass
                    if not step.optional and stop_on_failure:
                        return False
            return group_ok

        # Setup failure skips main steps but still runs teardown.
        setup_ok = run_group(replaced_setup, phase="setup", stop_on_failure=case.on_failure == "stop")
        if setup_ok and not failed:
            for step in replaced_steps:
                if not run_group([step], phase="steps", stop_on_failure=case.on_failure == "stop") and case.on_failure == "stop":
                    break
                if failed and case.on_failure == "stop":
                    break
        # Always run teardown, even after a failure or timeout.
        run_group(replaced_teardown, phase="teardown", stop_on_failure=True)

        status = "failed" if failed else "passed"
        duration_ms = int(max(0.0, self.clock() - started_monotonic) * 1000)
        report = {
            "case_key": case.id,
            "name": case.name,
            "status": status,
            "summary": failure_summary if status == "failed" else f"{len(replaced_steps)} step(s) passed",
            "started_at": started,
            "ended_at": self.wall_clock(),
            "duration_ms": duration_ms,
            "data": {
                "description": case.description,
                "priority": case.priority,
                "tags": list(case.tags),
                "browser": case.browser,
                "profile": case.profile,
                "usage": {"model_calls": total_calls, "cost_usd": round(total_cost, 6)},
                "step_count": len(steps_out),
            },
        }
        self.emit({"type": "case_finished", "case": case.id, "status": status, "summary": report["summary"]})
        return CaseOutcome(report=report, steps=steps_out, usage_calls=total_calls, usage_cost_usd=total_cost)

    def run_many(self, cases: Sequence[TestCase], *, variables: Mapping[str, str] | None = None) -> tuple[list[CaseOutcome], list[dict[str, Any]]]:
        outcomes: list[CaseOutcome] = []
        steps: list[dict[str, Any]] = []
        for case in cases:
            outcome = self.run(case, variables=variables, seq_start=len(steps))
            outcomes.append(outcome)
            steps.extend(outcome.steps)
        return outcomes, steps
