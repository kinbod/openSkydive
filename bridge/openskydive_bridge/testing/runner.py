"""Runs a configured-case and/or exploratory testing session and stores/uploads its report."""

from __future__ import annotations

import contextlib
import os
import sys
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping

from .case_engine import CaseRunner
from .case_model import TestCase, load_cases
from .coverage import ElementCoverage
from .explore import Budget, Charter, Explorer
from .report import ReportBuilder, ReportQueue, Uploader
from .safety import SessionPolicy, origin_of, normalize_origins, redactor_for, scrub_event, scrub_report, secret_variables, unparsed_origins


def _session_charter(session: Mapping[str, Any]) -> Charter:
    raw_mode = str(session.get("mode") or "mixed")
    start_url = str(session.get("startUrl") or session.get("baseUrl") or "")
    goal = str(session.get("goal") or session.get("charter") or "")
    if not start_url or not goal.strip():
        raise ValueError("Exploration needs a baseUrl/startUrl and a charter goal")
    origins_raw = session.get("allowedOrigins") or ""
    if isinstance(origins_raw, str):
        origins = [line.strip() for line in origins_raw.replace(",", "\n").splitlines() if line.strip()]
    else:
        origins = [str(item).strip() for item in origins_raw if str(item).strip()]
    budget = Budget(
        max_seconds=float(session.get("maxSeconds", 300)),
        max_steps=int(session.get("maxSteps", 40)),
        max_model_calls=int(session.get("maxModelCalls", 80)),
        max_cost_usd=float(session.get("maxCostUsd", 1.0)),
    )
    return Charter(
        name=str(session.get("name") or "Exploration"),
        goal=goal,
        start_url=start_url,
        allowed_origins=tuple(origins),
        budget=budget,
    )


def _cases_from_request(request: Mapping[str, Any]) -> list[TestCase]:
    if isinstance(request.get("casesYaml"), str) and request["casesYaml"].strip():
        return load_cases(request["casesYaml"])
    cases_raw = request.get("cases")
    if isinstance(cases_raw, list) and cases_raw:
        # Fallback for editor-shaped objects: serialize through YAML-like canonical names.
        import yaml

        from .case_model import CaseValidationError

        try:
            return load_cases(yaml.safe_dump({"cases": cases_raw}, sort_keys=False, allow_unicode=True))
        except CaseValidationError:
            raise
    return []


def run_session(
    request: Mapping[str, Any],
    queue_root: Path | str,
    *,
    env: Mapping[str, str] | None = None,
    browser_factory: Callable[[Mapping[str, Any]], Any] | None = None,
    actor_factory: Callable[[Mapping[str, str]], Any] | None = None,
    brain_factory: Callable[[Mapping[str, str]], Any] | None = None,
    events: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    env = dict(os.environ if env is None else env)
    session = dict(request.get("session") or {})
    mode = str(session.get("mode") or "mixed")
    run_id = str(request.get("run_id") or uuid.uuid4().hex)
    queue = ReportQueue(queue_root)
    store = queue.artifact_store(run_id)
    raw_events = events or (lambda _event: None)

    cases = _cases_from_request(request) if mode in ("cases", "mixed") else []
    if mode in ("cases", "mixed") and not cases:
        raise ValueError("The configured-case mode needs at least one valid test case")
    if mode not in ("cases", "explore", "mixed"):
        raise ValueError(f"unknown testing mode {mode!r}")

    base_url = str(session.get("baseUrl") or (cases[0].base_url if cases else "") or "")
    browser_name = str(session.get("browser") or (cases[0].browser if cases else "chrome") or "chrome")
    profile_name = str(session.get("profile") or (cases[0].profile if cases else "fresh") or "fresh")

    redactor = redactor_for(env, secret_variables(cases))
    events = lambda event: raw_events(scrub_event(event, redactor))
    events({"type": "run_started", "run_id": run_id, "mode": mode, "name": str(request.get("name") or "")})

    unreadable = unparsed_origins(session.get("allowedOrigins") or "")
    if unreadable:
        raise ValueError(
            "allowed origins need a scheme, such as http://127.0.0.1:8080; these name nothing: "
            + ", ".join(unreadable)
        )
    explicit_origins = normalize_origins(session.get("allowedOrigins") or "")
    origin_set = set(explicit_origins)
    if not explicit_origins:
        for url in [base_url, *(case.base_url for case in cases)]:
            origin = origin_of(url)
            if origin:
                origin_set.add(origin)
        if mode in ("explore", "mixed"):
            origin = origin_of(str(session.get("startUrl") or base_url or ""))
            if origin:
                origin_set.add(origin)
    allow_risky = bool(session.get("allowRisky", session.get("allow_risky", False)))
    policy = SessionPolicy(allowed_origins=tuple(sorted(origin_set)), allow_risky=allow_risky, redactor=redactor)
    # Screenshots go to the model only when the person asked: they cost tokens and can show test data.
    send_screenshots = bool(session.get("sendScreenshots", session.get("send_screenshots", False)))
    record_model_io = bool(session.get("recordModelIo", session.get("record_model_io", False)))

    builder = ReportBuilder(
        run_id=run_id,
        project_id=request.get("project_id"),
        target_url=base_url,
        browser=browser_name,
        profile=profile_name,
        name=str(request.get("name") or (cases[0].name if cases else "") or "Testing session"),
        charter=str(session.get("goal") or ""),
        model=str(request.get("model") or env.get("OPENSKYDIVE_MODEL") or ""),
        client_version=str(request.get("client_version") or ""),
    )
    upload_result: dict[str, Any] = {"status": "disabled"}
    failure: Exception | None = None

    if browser_factory is None:
        from .computer_use_browser import ComputerUseBrowser
        from .visual import local_visual_locator

        # A visual target is looked for by the same local model the agent's locate tool uses, when this machine can
        # run it. Without it the adapter says so at the step, rather than reporting a button nobody tried to find.
        browser_factory = lambda _session: ComputerUseBrowser(
            browser=browser_name, profile=profile_name, visual_locator=local_visual_locator(env)
        )
    try:
        browser = browser_factory(session)
        if actor_factory is None:
            from .actor import BridgeAgentActor

            actor_factory = lambda environment: BridgeAgentActor(environment)
        actor = actor_factory(env)
        # The brain plans exploration and, in every mode, suggests a replacement when a step's target is missing.
        # Constructing it costs nothing; it is only called when needed.
        if brain_factory is None:
            from .actor import ChatCompletionsBrain

            brain_factory = lambda environment: ChatCompletionsBrain(environment)
        brain = brain_factory(env)
    except Exception as error:
        detail = redactor.scrub(f"{type(error).__name__}: {error}")
        report = scrub_report(builder.set_artifacts(store.manifest()).build(status="failed", summary=detail), redactor)
        report_path = queue.enqueue(report)
        events({"type": "run_finished", "run_id": run_id, "status": "failed", "summary": report["summary"]})
        return {
            "ok": False,
            "run_id": run_id,
            "report_path": str(report_path),
            "status": report["status"],
            "summary": report["summary"],
            "report": report,
            "upload": {"status": "local"},
            "error": detail,
        }

    with contextlib.ExitStack() as stack:
        try:
            coverage = ElementCoverage()
            # Opening the browser belongs to the run: a session whose window never came up is still a session
            # that happened, and it leaves the same failed report a mid-step failure does. Whoever opens it closes
            # it: a browser the caller handed in already running is borrowed and stays open.
            if not getattr(browser, "_running", False):
                if hasattr(browser, "start"):
                    browser.start()
                    stack.callback(browser.close)
                elif hasattr(browser, "__enter__"):
                    browser = stack.enter_context(browser)
            if cases:
                # With screenshots enabled, a brain that can judge from the image takes aiVisual checks; otherwise the actor's text-only judge does.
                judge = brain if send_screenshots and brain is not None and callable(getattr(brain, "judge", None)) else None
                runner = CaseRunner(browser, actor=actor, judge=judge, healer=brain, artifacts=store, events=events, policy=policy, record_model_io=record_model_io, coverage=coverage)
                outcomes, _steps = runner.run_many(cases)
                builder.add_cases(outcomes)
            if mode in ("explore", "mixed"):
                charter = _session_charter(session)
                explorer = Explorer(browser, actor, brain, artifacts=store, events=events, policy=policy, include_screenshots=send_screenshots, record_model_io=record_model_io, coverage=coverage)
                result = explorer.run(charter)
                builder.add_exploration(result)
            builder.set_element_coverage(coverage.report())
            builder.set_artifacts(store.manifest())
            report = scrub_report(builder.build(), redactor)
            report_path = queue.enqueue(report)
        except Exception as error:
            failure = error
            detail = redactor.scrub(f"{type(error).__name__}: {error}")
            builder.set_element_coverage(coverage.report())
            report = scrub_report(builder.set_artifacts(store.manifest()).build(status="failed", summary=detail), redactor)
            report_path = queue.enqueue(report)
        finally:
            close_actor = getattr(actor, "close", None)
            if close_actor is not None:
                with contextlib.suppress(Exception):
                    close_actor()

    result_payload: dict[str, Any] = {
        "ok": failure is None,
        "run_id": run_id,
        "report_path": str(report_path),
        "status": report.get("status"),
        "summary": report.get("summary"),
        "report": report,
        "upload": upload_result,
    }
    if failure is not None:
        result_payload["error"] = redactor.scrub(f"{type(failure).__name__}: {failure}")
        return result_payload

    if session.get("upload") and str(session.get("backendUrl") or "").strip():
        token = env.get("OPENSKYDIVE_BACKEND_TOKEN", "").strip()
        if not token:
            upload_result.update({"status": "pending", "message": "No project token; saved locally"})
        else:
            try:
                uploader = Uploader(str(session["backendUrl"]), token)
                uploaded = uploader.upload_run(report, store)
                queue.mark_uploaded(run_id)
                upload_result.update({"status": "uploaded", "artifacts": uploaded.artifacts})
            except Exception as error:
                upload_result.update({"status": "pending", "message": redactor.scrub(f"{type(error).__name__}: {error}")})
    else:
        upload_result["status"] = "local"
    result_payload["upload"] = upload_result
    events({"type": "run_finished", "run_id": run_id, "status": report.get("status"), "summary": report.get("summary"), "upload": upload_result})
    return result_payload
