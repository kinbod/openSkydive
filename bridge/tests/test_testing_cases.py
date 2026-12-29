"""Tests for configured YAML web test cases and the real-GUI case engine."""

from __future__ import annotations

import pytest

from openskydive_bridge.testing.browser import ActorResult, ElementMatch, HealSuggestion, JudgeResult, ModelTrace, Observation, PageState
from openskydive_bridge.testing.coverage import ElementCoverage
from openskydive_bridge.testing.case_engine import CaseRunner
from openskydive_bridge.testing.case_model import (
    CaseValidationError,
    TestCase as CaseModel,
    dump_case,
    load_case,
    load_cases,
    substitute,
    validate_case_text,
)
from openskydive_bridge.testing.report import LocalArtifactStore


class FakeBrowser:
    def __init__(self, pages=None, elements=None, screenshot=b"\x89PNG\r\n\x1a\nfake"):
        self.pages = pages or {
            "https://app.test/": {"title": "Home", "text": "Welcome Home", "elements": [
                {"text": "Login", "role": "link", "name": "Login", "selector": "#login", "visual": "top login link", "point": (0.25, 0.2)},
                {"text": "Search", "role": "textbox", "name": "Search", "selector": "#q", "value": "old", "point": (0.5, 0.1)},
            ]},
            "https://app.test/login": {"title": "Login", "text": "Sign in form", "elements": [
                {"text": "Search", "role": "textbox", "name": "Search", "selector": "#q", "value": "old", "point": (0.5, 0.1)},
                {"text": "Sign in", "role": "button", "name": "Sign in", "selector": "form button", "visual": "green sign in button", "point": (0.5, 0.6)},
            ]},
        }
        self.current = "https://app.test/"
        self.calls: list[tuple] = []
        self.screenshot = screenshot
        self.console: dict[str, tuple] = {}
        self.network: dict[str, tuple] = {}
        self.typed: list[str] = []
        self.keys: list[str] = []
        self.downloads: list[str] = []
        self.doc = ""
        self._extra_elements: list[dict] = list(elements or [])
        self._script: dict[tuple, str] = {}

    def _page(self):
        page = self.pages.get(self.current, {"title": "", "text": "", "elements": []})
        elements = page.get("elements", []) + self._extra_elements
        return page, elements

    def state(self):
        page = self.pages.get(self.current, {})
        return PageState(self.current, page.get("title", ""))

    def observe(self):
        page, _ = self._page()
        return Observation(
            url=self.current,
            title=page.get("title", ""),
            text=page.get("text", ""),
            screenshot=self.screenshot,
            console_errors=tuple(self.console.get(self.current, ())),
            network_errors=tuple(self.network.get(self.current, ())),
        )

    def goto(self, url):
        self.calls.append(("goto", url))
        self.current = url

    def wait(self, seconds):
        self.calls.append(("wait", seconds))

    def refresh(self):
        self.calls.append(("refresh",))

    def _match(self, element):
        return ElementMatch(point=element["point"], description=element.get("text", ""), element_id=element.get("selector"), selector=element.get("selector"), rect={"x": 0, "y": 0, "w": 1, "h": 1})

    def find_text(self, text, *, exact=False, nth=0):
        self.calls.append(("find_text", text, exact, nth))
        _, elements = self._page()
        found = [el for el in elements if (el.get("text") == text if exact else text in el.get("text", ""))]
        return self._match(found[nth]) if len(found) > nth else None

    def find_role(self, role, name=None, *, nth=0):
        self.calls.append(("find_role", role, name, nth))
        _, elements = self._page()
        found = [el for el in elements if el.get("role") == role and (name is None or el.get("name") == name)]
        return self._match(found[nth]) if len(found) > nth else None

    def find_selector(self, selector, *, nth=0):
        self.calls.append(("find_selector", selector, nth))
        _, elements = self._page()
        found = [el for el in elements if el.get("selector") == selector]
        return self._match(found[nth]) if len(found) > nth else None

    def find_visual(self, description):
        self.calls.append(("find_visual", description))
        _, elements = self._page()
        found = [el for el in elements if el.get("visual") == description]
        return self._match(found[0]) if found else None

    def point(self, x, y):
        self.calls.append(("point", x, y))
        return ElementMatch(point=(x, y), description=f"point {x},{y}")

    def click(self, match):
        self.calls.append(("click", match.point, match.description))
        target = self._script.get(("click", match.description))
        if target:
            self.current = target
            self.calls.append(("navigated", target))

    def type_text(self, text):
        self.calls.append(("type_text", text))
        self.typed.append(text)
        for _, elements in [self._page()]:
            for element in elements:
                if element.get("role") == "textbox":
                    element["value"] = text
                    break

    def press(self, key):
        self.calls.append(("press", key))
        self.keys.append(key)

    def scroll(self, direction, amount):
        self.calls.append(("scroll", direction, amount))

    def select(self, match, value):
        self.calls.append(("select", match.description, value))

    def upload(self, match, path):
        self.calls.append(("upload", match.description, path))

    def download(self, match, save_as=None):
        self.calls.append(("download", match.description, save_as))
        self.downloads.append(save_as or "download.bin")
        return save_as or "download.bin"

    def read_value(self, match):
        self.calls.append(("read_value", match.description))
        _, elements = self._page()
        for element in elements:
            if element.get("point") == match.point:
                return element.get("value", "")
        return ""

    def fixture(self, name):
        self.calls.append(("fixture", name))

    # Page-action recorder used by ai steps; the real adapter installs a listener through CDP.
    def start_recording(self):
        self.calls.append(("start_recording",))

    def take_recorded_actions(self):
        actions, self.page_actions = getattr(self, "page_actions", []), []
        return actions

    # Interactive elements for heal suggestions and coverage; the real adapter lists them through CDP.
    def list_interactive_elements(self):
        self.calls.append(("list_interactive_elements",))
        _, elements = self._page()
        return [
            {"selector": item["selector"], "tag": "a" if item.get("role") == "link" else "button", "role": item.get("role"), "name": item.get("name")}
            for item in elements
            if item.get("selector")
        ]


class FakeActor:
    def __init__(self, *, act_ok=True, judge_passed=True, calls=1, cost=0.01):
        self.act_ok = act_ok
        self.judge_passed = judge_passed
        self.calls = calls
        self.cost = cost
        self.acted: list[str] = []
        self.judged: list[str] = []
        self.suggestions: list = []

    def act(self, instruction, observation, *, context=()):
        self.acted.append(instruction)
        return ActorResult(ok=self.act_ok, note="done" if self.act_ok else "could not do it", model_calls=self.calls, cost_usd=self.cost)

    def judge(self, instruction, observation):
        self.judged.append(instruction)
        return JudgeResult(passed=self.judge_passed, reason="looks right" if self.judge_passed else "wrong colour", model_calls=self.calls, cost_usd=self.cost)

    def suggest_locator(self, request, observation, candidates):
        self.suggestions.append(request)
        return HealSuggestion(found=True, locator={"selector": "#login", "fallback": [{"role": "link", "name": "Login"}]}, reason="closest match", model_calls=self.calls, cost_usd=self.cost)


SAMPLE = """
version: 1
id: login-flow
name: Login flow
description: Signs in
tags: [smoke, auth]
priority: P1
baseUrl: https://app.test/
browser: chrome
profile: fresh
variables:
  user: tester
setup:
  - id: reset
    action: fixture
    name: reset_test_data
steps:
  - id: open
    action: goto
    url: /
  - id: click-login
    action: click
    title: Open login
    target:
      text: Login
      fallback:
        - role: link
          name: Login
        - selector: "#login"
  - id: sign-in
    action: ai
    instruction: Sign in as {{user}}
  - id: fill
    action: type
    target:
      selector: "#q"
    text: "{{user}}"
  - id: value-check
    action: assert
    checks:
      - url: https://app.test/login
      - title:
          contains: Log
      - visibleText: Sign in
      - elementVisible:
          role: button
          name: Sign in
      - elementValue:
          target:
            selector: "#q"
          value: "{{user}}"
      - aiVisual: "the button is green"
teardown:
  - id: clear
    action: fixture
    name: clear_test_data
"""


def test_load_case_parses_all_locator_and_check_types():
    case = load_case(SAMPLE)
    assert case.id == "login-flow"
    assert case.base_url == "https://app.test/"
    assert case.tags == ("smoke", "auth")
    assert [step.action for step in case.setup] == ["fixture"]
    assert [step.action for step in case.steps] == ["goto", "click", "ai", "type", "assert"]
    click = case.steps[1]
    assert click.target is not None
    assert click.target.kind == "text" and click.target.value == "Login"
    assert [item.kind for item in click.target.fallback] == ["role", "selector"]
    assert click.target.fallback[0].name == "Login"
    checks = case.steps[4].checks
    assert [check.kind for check in checks] == ["url", "title", "visibleText", "elementVisible", "elementValue", "aiVisual"]
    assert checks[4].locator is not None and checks[4].locator.kind == "selector"

    dumped = dump_case(case)
    again = load_case(dumped)
    assert again == case


def test_point_locator_normalized_and_serialized():
    case = load_cases(
        """
        cases:
          - id: point-case
            name: Point case
            steps:
              - id: tap
                action: click
                target:
                  point: {x: 0.5, y: 0.25}
        """
    )[0]
    target = case.steps[0].target
    assert target is not None and target.kind == "point" and (target.x, target.y) == (0.5, 0.25)
    assert dump_case(case)
    assert "point:" in dump_case(case)
    assert load_case(dump_case(case)) == case
    errors = validate_case_text("id: bad\nname: Bad\nsteps:\n  - action: click\n    target: {point: {x: 2, y: 0.1}}\n")
    assert errors and "at most 1.0" in errors[0]


@pytest.mark.parametrize(
    "yaml_text,message",
    [
        ("id: x\nname: X\nsteps: []\n", "at least one step"),
        ("id: x\nname: X\nsteps:\n  - action: jump\n", "unknown action"),
        ("id: x\nname: X\nsteps:\n  - action: click\n", "click needs target"),
        ("id: x\nname: X\nsteps:\n  - id: a\n    action: refresh\n  - id: a\n    action: refresh\n", "duplicate step"),
        ("id: x\nname: X\nsteps:\n  - action: click\n    target:\n      text: a\n      role: button\n", "exactly one locator"),
        ("id: x\nname: X\nsteps:\n  - action: assert\n    checks:\n      - mystery: yep\n", "unknown check"),
        ("id: x\nname: X\nsteps:\n  - action: click\n    target:\n      text: a\n    extra: 1\n", "unknown field"),
        # Checks on a step that acts would fail the step after the click was sent, and a retry would click again.
        ("id: x\nname: X\nsteps:\n  - action: click\n    target:\n      text: a\n    checks:\n      - visibleText: b\n", "checks are only allowed on assert steps"),
        ("id: x\nname: X\nsteps:\n  - action: goto\n    url: /\n", None),  # valid control
    ],
)
def test_validation_rejects_bad_cases(yaml_text, message):
    if message is None:
        assert validate_case_text(yaml_text) == []
        return
    with pytest.raises(CaseValidationError) as caught:
        load_cases(yaml_text)
    assert message in str(caught.value)


def test_visible_text_falls_back_to_the_rendered_page():
    # Chrome leaves a bare <label> out of the accessibility tree, so the tree alone says a visible word is missing.
    class TreeBlind(FakeBrowser):
        def page_text(self):
            return "Score 0 Best 0 Join the numbers and get to the 2048 tile"

    case = load_case("id: t\nname: T\nsteps:\n  - id: a\n    action: assert\n    checks:\n      - visibleText: Score\n")
    outcome = CaseRunner(TreeBlind()).run(case)
    assert outcome.steps[0]["status"] == "passed", outcome.steps[0]
    assert "page text" in outcome.steps[0]["assertions"][0]["message"], outcome.steps[0]["assertions"][0]

    # Still absent when the page does not show it either.
    case = load_case("id: t\nname: T\nsteps:\n  - id: a\n    action: assert\n    checks:\n      - visibleText: Goodbye\n")
    outcome = CaseRunner(TreeBlind()).run(case)
    assert outcome.steps[0]["status"] == "failed"

    # An adapter that cannot read the page keeps the old answer, from the tree alone.
    outcome = CaseRunner(FakeBrowser()).run(load_case("id: t\nname: T\nsteps:\n  - id: a\n    action: assert\n    checks:\n      - visibleText: Welcome\n"))
    assert outcome.steps[0]["status"] == "passed"
    assert "page text" not in outcome.steps[0]["assertions"][0]["message"]


def test_visible_text_ignores_case_unless_exact_is_asked():
    # A site that shows "SCORE" because its CSS upper-cases the label says the same words a person reads, and the
    # text locator already matches without regard to case. Only an exact check keeps the difference.
    loose = load_case("id: t\nname: T\nsteps:\n  - id: a\n    action: assert\n    checks:\n      - visibleText: WELCOME HOME\n")
    assert CaseRunner(FakeBrowser()).run(loose).steps[0]["status"] == "passed"
    strict = load_case(
        "id: t\nname: T\nsteps:\n  - id: a\n    action: assert\n    checks:\n      - visibleText: {value: welcome home, exact: true}\n"
    )
    assert CaseRunner(FakeBrowser()).run(strict).steps[0]["status"] == "failed"


def test_substitute_unknown_variable_is_rejected():
    assert substitute("hello {{ name }}", {"name": "Ada"}) == "hello Ada"
    with pytest.raises(CaseValidationError, match="unknown variable 'missing'"):
        substitute("{{missing}}", {})


def test_case_runner_executes_real_gui_steps_assertions_and_ai(tmp_path):
    browser = FakeBrowser()
    browser._script[("click", "Login")] = "https://app.test/login"
    actor = FakeActor()
    store = LocalArtifactStore(tmp_path, "run-1")
    events: list[dict] = []
    runner = CaseRunner(browser, actor=actor, artifacts=store, events=events.append)
    case = load_case(SAMPLE)

    outcome = runner.run(case, variables={"user": "ada"})

    assert outcome.report["status"] == "passed", outcome.report
    assert outcome.report["case_key"] == "login-flow"
    assert len(outcome.steps) == 7  # setup 1 + steps 5 + teardown 1
    assert [step["action"] for step in outcome.steps] == ["fixture", "goto", "click", "ai", "type", "assert", "fixture"]
    assert [step["status"] for step in outcome.steps] == ["passed"] * 7
    assert outcome.steps[0]["step_id"] == "login-flow-reset"
    assert outcome.steps[2]["result"]["locator"]["matched"] == "text='Login'"
    assert actor.acted == ["Sign in as ada"]
    assert actor.judged == ["the button is green"]
    # Typed text/passwords must not be written to the report.
    assert "ada" not in str(outcome.steps[4])
    assert outcome.steps[4]["result"]["typed_length"] == 3
    assertions = outcome.steps[5]["assertions"]
    assert len(assertions) == 6 and all(item["passed"] for item in assertions)
    assert assertions[4]["expected"] == "ada" and assertions[4]["actual"] == "ada"
    assert outcome.usage_calls == 2  # act + judge
    assert round(outcome.usage_cost_usd, 4) == 0.02
    assert outcome.report["duration_ms"] >= 0
    assert [event["type"] for event in events].count("case_started") == 1
    assert ("fixture", "reset_test_data") in browser.calls
    assert ("fixture", "clear_test_data") in browser.calls


def test_locator_fallback_and_failure_trace(tmp_path):
    browser = FakeBrowser()
    # Change the text so the text locator misses, but its selector fallback still matches.
    for element in browser.pages["https://app.test/"]["elements"]:
        if element.get("text") == "Login":
            element["text"] = "Log in"
    store = LocalArtifactStore(tmp_path, "run-1")
    runner = CaseRunner(browser, artifacts=store)
    case = load_case(
        """
        id: fallback
        name: Fallback
        steps:
          - id: click-it
            action: click
            target:
              text: Login
              fallback:
                - selector: "#login"
          - id: next
            action: refresh
        teardown:
          - id: cleanup
            action: fixture
            name: clean
        """
    )
    outcome = runner.run(case)
    assert outcome.report["status"] == "passed"
    assert len(outcome.steps) == 3
    click = outcome.steps[0]
    assert click["status"] == "passed"
    assert click["result"]["locator"]["matched"] == "selector='#login'"
    assert [item["matched"] for item in click["result"]["locator"]["attempts"]] == [False, True]
    assert outcome.steps[2]["action"] == "fixture"
    assert store.manifest() == []


def test_a_visual_target_the_runner_cannot_see_says_so_and_still_tries_its_fallback():
    class VisualBlind(FakeBrowser):
        def find_visual(self, description):
            raise RuntimeError("no visual locator is configured for this runner")

    case = load_case(
        "id: v\nname: V\nsteps:\n  - id: c\n    action: click\n    target:\n      visual: the blue sign in button\n"
        "      fallback:\n        - text: Login\n"
    )
    outcome = CaseRunner(VisualBlind()).run(case)
    assert outcome.report["status"] == "passed"
    attempts = outcome.steps[0]["result"]["locator"]["attempts"]
    # Without the reason, the report would only say the button was not found, and a person would look at the page.
    assert attempts[0]["matched"] is False and "no visual locator" in attempts[0]["error"]
    assert attempts[1]["matched"] is True


def test_locator_failure_records_attempts_and_runs_teardown(tmp_path):
    browser = FakeBrowser()
    store = LocalArtifactStore(tmp_path, "run-1")
    runner = CaseRunner(browser, artifacts=store)
    case = load_case(
        """
        id: missing
        name: Missing target
        steps:
          - id: click-it
            action: click
            target:
              text: Missing
              fallback:
                - selector: "#nope"
          - id: never
            action: refresh
        teardown:
          - id: cleanup
            action: fixture
            name: clean
        """
    )
    outcome = runner.run(case)
    assert outcome.report["status"] == "failed"
    assert len(outcome.steps) == 2  # failed step + teardown still runs
    failed = outcome.steps[0]
    assert failed["status"] == "failed"
    assert failed["result"]["locator"]["matched"] is None
    assert [item["matched"] for item in failed["result"]["locator"]["attempts"]] == [False, False]
    assert outcome.steps[1]["action"] == "fixture"
    assert store.manifest(), "failure screenshot should be stored"
    assert store.manifest()[0]["step_key"] == "missing-click-it"
    assert store.manifest()[0]["kind"] == "screenshot"


def test_failed_assertion_records_each_check_and_screenshot(tmp_path):
    browser = FakeBrowser()
    store = LocalArtifactStore(tmp_path, "run-1")
    runner = CaseRunner(browser, artifacts=store)
    case = load_case(
        """
        id: check-fail
        name: Check fail
        steps:
          - id: check
            action: assert
            checks:
              - visibleText: missing text
              - url: https://app.test/
        """
    )
    outcome = runner.run(case)
    assert outcome.report["status"] == "failed"
    assertions = outcome.steps[0]["assertions"]
    assert [item["passed"] for item in assertions] == [False, True]
    assert assertions[0]["kind"] == "visibleText"
    assert "screenshot" in outcome.steps[0]["result"]
    assert store.manifest()[0]["filename"].endswith(".png")


def test_optional_step_failure_keeps_case_passing():
    browser = FakeBrowser()
    runner = CaseRunner(browser)
    case = load_case(
        """
        id: optional
        name: Optional
        steps:
          - id: oops
            action: click
            optional: true
            target:
              text: Does not exist
          - id: still-runs
            action: assert
            checks:
              - visibleText: Welcome
        """
    )
    outcome = runner.run(case)
    assert outcome.report["status"] == "passed"
    assert [step["status"] for step in outcome.steps] == ["failed", "passed"]
    assert outcome.steps[0]["error"].startswith("could not find target")


def test_ai_step_and_check_fail_when_no_actor_or_actor_fails():
    browser = FakeBrowser()
    runner = CaseRunner(browser)
    case = load_case("id: ai\nname: AI\nsteps:\n  - id: do\n    action: ai\n    instruction: Do something\n")
    outcome = runner.run(case)
    assert outcome.report["status"] == "failed"
    assert "no AI actor" in outcome.steps[0]["error"]

    failing = CaseRunner(browser, actor=FakeActor(act_ok=False))
    outcome = failing.run(load_case("id: ai2\nname: AI2\nsteps:\n  - id: do\n    action: ai\n    instruction: Do something\n"))
    assert outcome.report["status"] == "failed"
    assert "could not do it" in outcome.steps[0]["error"]


def test_case_on_failure_continue_runs_following_steps():
    browser = FakeBrowser()
    runner = CaseRunner(browser)
    case = load_case(
        """
        id: keep-going
        name: Keep going
        onFailure: continue
        steps:
          - id: bad
            action: click
            target: {text: Missing}
          - id: after
            action: assert
            checks:
              - visibleText: Welcome
        """
    )
    outcome = runner.run(case)
    assert outcome.report["status"] == "failed"
    assert [step["status"] for step in outcome.steps] == ["failed", "passed"]


def _clocked(browser):
    """A clock that only moves when the browser is asked to wait, so condition waits never sleep in tests."""
    now = [0.0]

    def clock():
        return now[0]

    original_wait = browser.wait

    def wait(seconds):
        now[0] += max(0.0, seconds)
        original_wait(seconds)

    browser.wait = wait
    return clock


def test_wait_until_text_passes_once_the_text_appears():
    browser = FakeBrowser()
    clock = _clocked(browser)
    polls = {"count": 0}
    original_observe = browser.observe

    def observe():
        polls["count"] += 1
        seen = original_observe()
        if polls["count"] < 3:
            return Observation(url=seen.url, title=seen.title, text="Loading")
        return Observation(url=seen.url, title=seen.title, text="Ready")

    browser.observe = observe
    runner = CaseRunner(browser, clock=clock)
    case = load_case(
        """
        id: wait-text
        name: Wait for text
        steps:
          - id: wait
            action: wait
            until:
              text: Ready
            timeout: 5
        """
    )
    outcome = runner.run(case)
    assert outcome.report["status"] == "passed"
    step = outcome.steps[0]
    assert step["result"]["until"] == {"text": "Ready"}
    assert step["result"]["waited_ms"] >= 0
    assert polls["count"] == 3


def test_wait_until_url_and_selector_pass_once_both_hold():
    browser = FakeBrowser()
    clock = _clocked(browser)
    polls = {"count": 0}
    original_state = browser.state
    original_find_selector = browser.find_selector

    def state():
        polls["count"] += 1
        if polls["count"] >= 2:
            browser.current = "https://app.test/dashboard"
        return original_state()

    def find_selector(selector, *, nth=0):
        if polls["count"] >= 2 and not browser._extra_elements:
            browser._extra_elements.append({"text": "Stats", "selector": "#stats", "point": (0.1, 0.1)})
        return original_find_selector(selector, nth=nth)

    browser.state = state
    browser.find_selector = find_selector
    runner = CaseRunner(browser, clock=clock)
    case = load_case(
        """
        id: wait-page
        name: Wait for page
        steps:
          - id: wait
            action: wait
            until:
              url: {contains: /dashboard}
              selector: "#stats"
            timeout: 5
        """
    )
    outcome = runner.run(case)
    assert outcome.report["status"] == "passed"
    assert outcome.steps[0]["result"]["until"] == {"url": {"contains": "/dashboard"}, "selector": "#stats"}


def test_wait_until_times_out_with_a_clear_error():
    browser = FakeBrowser()
    clock = _clocked(browser)
    runner = CaseRunner(browser, clock=clock)
    case = load_case(
        """
        id: wait-timeout
        name: Wait timeout
        steps:
          - id: wait
            action: wait
            until:
              text: Never shown
            timeout: 2
        """
    )
    outcome = runner.run(case)
    assert outcome.report["status"] == "failed"
    error = outcome.steps[0]["error"]
    assert "timed out" in error and "text" in error


def test_wait_until_validation():
    case = load_case(
        """
        id: w
        name: W
        steps:
          - id: wait
            action: wait
            until:
              url: {contains: /dash}
              text: Ready
              selector: "#stats"
            timeout: 3
        """
    )
    step = case.steps[0]
    assert step.params["until"] == {"url": {"contains": "/dash"}, "text": "Ready", "selector": "#stats"}
    assert step.timeout == 3
    assert load_case(dump_case(case)) == case

    with pytest.raises(CaseValidationError, match="until"):
        load_case("id: w\nname: W\nsteps:\n  - id: wait\n    action: wait\n    until: {bogus: 1}\n")
    with pytest.raises(CaseValidationError, match="until"):
        load_case("id: w\nname: W\nsteps:\n  - id: wait\n    action: wait\n    until: ready\n")
    with pytest.raises(CaseValidationError, match="until"):
        load_case("id: w\nname: W\nsteps:\n  - id: wait\n    action: wait\n    until: {}\n")
    with pytest.raises(CaseValidationError, match="until"):
        load_case("id: w\nname: W\nsteps:\n  - id: wait\n    action: wait\n    seconds: 1\n    until: {text: Ready}\n")


def test_step_retries_pass_on_a_later_attempt_and_mark_the_step_flaky():
    browser = FakeBrowser()
    calls = {"count": 0}
    original_find_text = browser.find_text

    def find_text(text, **options):
        calls["count"] += 1
        return None if calls["count"] == 1 else original_find_text(text, **options)

    browser.find_text = find_text
    events: list[dict] = []
    runner = CaseRunner(browser, events=events.append)
    case = load_case(
        """
        id: retry
        name: Retry
        steps:
          - id: click
            action: click
            retries: 2
            target: {text: Login}
        """
    )
    outcome = runner.run(case)
    assert outcome.report["status"] == "passed"
    step = outcome.steps[0]
    assert step["attempts"] == 2
    assert step["flaky"] is True
    retries = [event for event in events if event["type"] == "step_retry"]
    assert [(event["step"], event["attempt"], event["error"]) for event in retries] == [("click", 2, "could not find target: text='Login'")]


def test_step_retries_exhausted_reports_every_attempt():
    browser = FakeBrowser()
    runner = CaseRunner(browser)
    case = load_case(
        """
        id: retry-fail
        name: Retry fail
        steps:
          - id: click
            action: click
            retries: 2
            target: {text: Missing}
        """
    )
    outcome = runner.run(case)
    assert outcome.report["status"] == "failed"
    assert outcome.steps[0]["attempts"] == 3
    assert outcome.steps[0]["flaky"] is False


def test_step_without_retries_runs_once():
    browser = FakeBrowser()
    runner = CaseRunner(browser)
    case = load_case("id: once\nname: Once\nsteps:\n  - id: click\n    action: click\n    target: {text: Missing}\n")
    outcome = runner.run(case)
    assert outcome.report["status"] == "failed"
    assert outcome.steps[0]["attempts"] == 1
    assert outcome.steps[0]["flaky"] is False


def test_step_retries_validation():
    case = load_case("id: r\nname: R\nsteps:\n  - id: a\n    action: goto\n    url: /\n    retries: 2\n")
    assert case.steps[0].retries == 2
    assert load_case(dump_case(case)) == case
    with pytest.raises(CaseValidationError, match="retries"):
        load_case("id: r\nname: R\nsteps:\n  - id: a\n    action: goto\n    url: /\n    retries: -1\n")
    with pytest.raises(CaseValidationError, match="retries"):
        load_case("id: r\nname: R\nsteps:\n  - id: a\n    action: goto\n    url: /\n    retries: many\n")


def test_ai_visual_check_uses_a_vision_judge_when_one_is_configured():
    class VisionJudge:
        def __init__(self):
            self.seen: list[tuple[str, bytes]] = []

        def judge(self, instruction, observation):
            self.seen.append((instruction, observation.screenshot))
            return JudgeResult(passed=True, reason="the button is green", visual=True)

    case = load_case("id: v\nname: V\nsteps:\n  - id: look\n    action: assert\n    checks:\n      - aiVisual: the button is green\n")
    browser = FakeBrowser(screenshot=b"\x89PNG\r\n\x1a\nshot")
    judge = VisionJudge()
    outcome = CaseRunner(browser, actor=FakeActor(), judge=judge).run(case)
    assert outcome.report["status"] == "passed"
    assert judge.seen == [("the button is green", b"\x89PNG\r\n\x1a\nshot")]
    assert outcome.steps[0]["assertions"][0]["message"] == "aiVisual (screenshot): the button is green"

    outcome = CaseRunner(browser, actor=FakeActor()).run(case)
    assert outcome.steps[0]["assertions"][0]["message"] == "aiVisual (text only): looks right"


def test_ai_step_records_the_actions_the_page_received_and_learns_a_target():
    browser = FakeBrowser()
    browser.page_actions = [{"kind": "click", "selector": "#login", "tag": "a", "role": "link", "name": "Login"}]
    runner = CaseRunner(browser, actor=FakeActor())
    case = load_case("id: ai-rec\nname: AI rec\nsteps:\n  - id: do\n    action: ai\n    instruction: Sign in\n")
    expected = list(browser.page_actions)
    outcome = runner.run(case)
    assert outcome.report["status"] == "passed"
    ai = outcome.steps[0]["result"]["ai"]
    assert ai["actions"] == expected
    assert ai["replayed"] is False
    assert ai["learned"] == {"target": {"selector": "#login", "fallback": [{"role": "link", "name": "Login"}, {"text": "Login"}]}}
    assert ("start_recording",) in browser.calls
    assert browser.take_recorded_actions() == []  # the engine took them


def test_an_ai_step_that_recorded_nothing_says_why_the_page_saw_nothing():
    # An empty action list reads as "the agent did nothing", and people believe it. When the page can say
    # what happened to the listener, that answer belongs in the report next to the empty list.
    class SilentBrowser(FakeBrowser):
        def take_recorded_actions(self):
            return []

        def recording_state(self):
            return {"cdp": True, "listener": False, "page": "https://site.test/"}

    outcome = CaseRunner(SilentBrowser(), actor=FakeActor()).run(
        load_case("id: ai-silent\nname: s\nsteps:\n  - id: do\n    action: ai\n    instruction: Sign in\n")
    )
    assert outcome.steps[0]["result"]["ai"]["recorder"] == {"cdp": True, "listener": False, "page": "https://site.test/"}

    # An adapter that cannot answer adds nothing, rather than an empty excuse.
    quiet = FakeBrowser()
    quiet.page_actions = []
    plain = CaseRunner(quiet, actor=FakeActor()).run(
        load_case("id: ai-quiet\nname: q\nsteps:\n  - id: do\n    action: ai\n    instruction: Sign in\n")
    )
    assert "recorder" not in plain.steps[0]["result"]["ai"]


def test_ai_step_without_a_recorder_or_with_more_than_one_action_learns_nothing():
    plain = FakeBrowser()
    # A click and then typing is not one deterministic action, so nothing is offered to keep.
    plain.page_actions = [
        {"kind": "click", "selector": "#login", "tag": "a", "role": "link", "name": "Login"},
        {"kind": "type", "selector": "#q", "tag": "input", "role": "textbox", "name": "Search", "valueLength": 6},
    ]
    expected = list(plain.page_actions)
    case = load_case("id: ai-rec\nname: AI rec\nsteps:\n  - id: do\n    action: ai\n    instruction: Sign in\n")
    outcome = CaseRunner(plain, actor=FakeActor()).run(case)
    assert outcome.steps[0]["result"]["ai"]["actions"] == expected
    assert outcome.steps[0]["result"]["ai"]["learned"] is None

    class NoRecorder(FakeBrowser):
        start_recording = None
        take_recorded_actions = None

    outcome = CaseRunner(NoRecorder(), actor=FakeActor()).run(case)
    assert outcome.steps[0]["result"]["ai"]["actions"] == []
    assert outcome.steps[0]["result"]["ai"]["learned"] is None


def test_ai_step_replays_a_learned_target_without_calling_the_model():
    browser = FakeBrowser()
    actor = FakeActor()
    case = load_case(
        "id: ai-replay\nname: AI replay\nsteps:\n"
        "  - id: do\n    action: ai\n    instruction: Sign in\n"
        "    learned:\n      target: { selector: '#missing', fallback: [{ role: link, name: Login }] }\n"
    )
    outcome = CaseRunner(browser, actor=actor).run(case)
    assert outcome.report["status"] == "passed"
    ai = outcome.steps[0]["result"]["ai"]
    assert ai["replayed"] is True
    assert ai["locator"]["matched"].startswith("role=")
    assert ("click", (0.25, 0.2), "Login") in browser.calls
    # The model was not asked, and nothing new is learned from a replay.
    assert outcome.usage_calls == 0
    assert ai.get("learned") is None
    assert ("start_recording",) not in browser.calls


def test_ai_step_falls_back_to_the_model_when_the_learned_target_is_gone():
    browser = FakeBrowser()
    browser.page_actions = [{"kind": "click", "selector": "#login", "tag": "a", "role": "link", "name": "Login"}]
    case = load_case(
        "id: ai-replay\nname: AI replay\nsteps:\n"
        "  - id: do\n    action: ai\n    instruction: Sign in\n"
        "    learned:\n      target: { selector: '#gone' }\n"
    )
    outcome = CaseRunner(browser, actor=FakeActor()).run(case)
    assert outcome.report["status"] == "passed"
    ai = outcome.steps[0]["result"]["ai"]
    assert ai["replayed"] is False
    assert "could not find target" in ai["replay_error"]
    assert outcome.usage_calls == 1
    assert ai["learned"] == {"target": {"selector": "#login", "fallback": [{"role": "link", "name": "Login"}, {"text": "Login"}]}}


def test_ai_step_replay_does_not_hand_a_failed_click_to_the_model():
    class ClickFails(FakeBrowser):
        def click(self, match):
            raise RuntimeError("window closed")

    case = load_case(
        "id: ai-replay\nname: AI replay\nsteps:\n"
        "  - id: do\n    action: ai\n    instruction: Sign in\n"
        "    learned:\n      target: { selector: '#login' }\n"
    )
    outcome = CaseRunner(ClickFails(), actor=FakeActor()).run(case)
    assert outcome.report["status"] == "failed"
    assert "window closed" in outcome.steps[0]["error"]
    assert outcome.usage_calls == 0


HEAL_CASE = "id: heal\nname: Heal\nsteps:\n  - id: c\n    action: click\n    target: { text: Log in }\n"


def test_a_missing_target_gets_a_suggested_replacement_in_the_report_and_is_never_executed():
    browser = FakeBrowser()
    healer = FakeActor()
    outcome = CaseRunner(browser, actor=FakeActor(), healer=healer).run(load_case(HEAL_CASE))
    assert outcome.report["status"] == "failed"
    step = outcome.steps[0]
    assert step["result"]["locator"]["matched"] is None
    assert step["result"]["heal"] == {
        "found": True,
        "looked_for": "text='Log in'",
        "suggested": {"selector": "#login", "fallback": [{"role": "link", "name": "Login"}]},
        "reason": "closest match",
    }
    # The model was shown what the step looked for and what the page offers; its pick was not clicked.
    request = healer.suggestions[0]
    assert request == {"action": "click", "title": "click", "target": "text='Log in'", "url": "https://app.test/"}
    assert ("list_interactive_elements",) in browser.calls
    assert not any(call[0] == "click" for call in browser.calls)
    assert outcome.usage_calls == 1


def test_heal_suggestion_needs_a_healer_and_a_browser_that_lists_elements_and_survives_errors():
    # No healer: nothing is asked, nothing is recorded.
    outcome = CaseRunner(FakeBrowser(), actor=FakeActor()).run(load_case(HEAL_CASE))
    assert "heal" not in outcome.steps[0]["result"]

    class NoLister(FakeBrowser):
        list_interactive_elements = None

    outcome = CaseRunner(NoLister(), actor=FakeActor(), healer=FakeActor()).run(load_case(HEAL_CASE))
    assert "heal" not in outcome.steps[0]["result"]

    class FailingHealer(FakeActor):
        def suggest_locator(self, request, observation, candidates):
            raise RuntimeError("no provider")

    outcome = CaseRunner(FakeBrowser(), actor=FakeActor(), healer=FailingHealer()).run(load_case(HEAL_CASE))
    assert outcome.steps[0]["result"]["heal"] == {"found": False, "looked_for": "text='Log in'", "reason": "RuntimeError: no provider"}
    assert outcome.usage_calls == 0

    # A step that failed for another reason (an assertion) is not a missing target.
    assert_case = load_case("id: a\nname: A\nsteps:\n  - id: g\n    action: goto\n    url: https://app.test/\n  - id: s\n    action: assert\n    checks:\n      - visibleText: Not here\n")
    outcome = CaseRunner(FakeBrowser(), actor=FakeActor(), healer=FakeActor()).run(assert_case)
    assert outcome.report["status"] == "failed"
    assert "heal" not in outcome.steps[1]["result"]


def test_heal_suggestion_is_asked_once_after_the_last_retry():
    healer = FakeActor()
    case = load_case("id: heal\nname: Heal\nsteps:\n  - id: c\n    action: click\n    retries: 2\n    target: { text: Log in }\n")
    outcome = CaseRunner(FakeBrowser(), actor=FakeActor(), healer=healer).run(case)
    assert outcome.steps[0]["attempts"] == 3
    assert len(healer.suggestions) == 1
    assert outcome.usage_calls == 1


class TracingActor(FakeActor):
    """Every model call carries what it was asked and what it answered."""

    def act(self, instruction, observation, *, context=()):
        self.acted.append(instruction)
        return ActorResult(ok=True, note="done", model_calls=1, trace=ModelTrace(purpose="act", prompt=f"page: {observation.url}\n{instruction}", response="done", model="test-model"))

    def judge(self, instruction, observation):
        self.judged.append(instruction)
        return JudgeResult(passed=True, reason="ok", trace=ModelTrace(purpose="judge", prompt=instruction, response="PASS ok", model="test-model"))

    def suggest_locator(self, request, observation, candidates):
        self.suggestions.append(request)
        return HealSuggestion(found=True, locator={"selector": "#login"}, reason="r", trace=ModelTrace(purpose="suggest", prompt="p", response="s", model="test-model"))


def test_model_io_is_recorded_per_step_only_when_the_session_asks_for_it():
    case = load_case(
        "id: t\nname: T\nsteps:\n  - id: a\n    action: ai\n    instruction: Sign in\n"
        "  - id: v\n    action: assert\n    checks:\n      - aiVisual: looks right\n"
    )
    outcome = CaseRunner(FakeBrowser(), actor=TracingActor(), judge=TracingActor(), record_model_io=True).run(case)
    assert [item["purpose"] for item in outcome.steps[0]["result"]["model"]] == ["act"]
    assert outcome.steps[0]["result"]["model"][0] == {"purpose": "act", "prompt": "page: https://app.test/\nSign in", "response": "done", "model": "test-model"}
    assert [item["purpose"] for item in outcome.steps[1]["result"]["model"]] == ["judge"]
    assert outcome.steps[1]["result"]["model"][0]["response"] == "PASS ok"

    # Off by default: nothing of the sort is kept.
    outcome = CaseRunner(FakeBrowser(), actor=TracingActor(), judge=TracingActor()).run(case)
    assert "model" not in outcome.steps[0]["result"]
    assert "model" not in outcome.steps[1]["result"]

    # A heal suggestion's call is traced the same way.
    outcome = CaseRunner(FakeBrowser(), actor=TracingActor(), healer=TracingActor(), record_model_io=True).run(load_case(HEAL_CASE))
    assert [item["purpose"] for item in outcome.steps[0]["result"]["model"]] == ["suggest"]


def test_no_model_io_is_kept_for_a_page_that_shows_a_password_field():
    # A sign-in page's words are the last thing to put in a report that may be uploaded, so the switch does not reach it.
    pages = {"https://app.test/": {"title": "Login", "text": "3 text field Password, Protected: true", "elements": []}}
    case = load_case(
        "id: t\nname: T\nsteps:\n  - id: a\n    action: ai\n    instruction: Sign in\n"
        "  - id: v\n    action: assert\n    checks:\n      - aiVisual: looks right\n"
    )
    outcome = CaseRunner(FakeBrowser(pages=pages), actor=TracingActor(), judge=TracingActor(), record_model_io=True).run(case)
    assert "model" not in outcome.steps[0]["result"]
    assert "model" not in outcome.steps[1]["result"]
    # The calls still ran and still counted; only their words are not kept.
    assert outcome.steps[0]["status"] == "passed"
    assert outcome.usage_calls == 2

    # A step whose target went missing on such a page gets no suggestion trace either.
    outcome = CaseRunner(FakeBrowser(pages=pages), actor=TracingActor(), healer=TracingActor(), record_model_io=True).run(load_case(HEAL_CASE))
    assert "model" not in outcome.steps[0]["result"]
    assert outcome.steps[0]["result"]["heal"]["found"] is True


COVERAGE_CASE = (
    "id: cov\nname: Cov\nsteps:\n"
    "  - id: go\n    action: goto\n    url: https://app.test/\n"
    "  - id: click\n    action: click\n    target: { selector: '#login' }\n"
    "  - id: ai\n    action: ai\n    instruction: search for shoes\n"
)


def test_element_coverage_lists_what_each_page_showed_and_what_was_never_operated():
    coverage = ElementCoverage()
    browser = FakeBrowser(elements=[{"text": "Docs", "role": "link", "name": "Docs", "selector": "#docs", "point": (0.1, 0.1)}])
    browser.page_actions = [{"kind": "type", "selector": "#q", "valueLength": "5", "url": "https://app.test/"}]
    outcome = CaseRunner(browser, actor=FakeActor(), coverage=coverage).run(load_case(COVERAGE_CASE))
    assert outcome.report["status"] == "passed"
    # The click step's resolved target and the ai step's recorded typing count; the Docs link was only seen.
    assert coverage.report() == [
        {
            "url": "https://app.test/",
            "seen": 3,
            "operated": 2,
            "missing": [{"selector": "#docs", "tag": "a", "role": "link", "name": "Docs"}],
        }
    ]

    # A learned target replayed without the model is a click like any other.
    learned = load_case(COVERAGE_CASE.replace("    instruction: search for shoes\n", "    instruction: search for shoes\n    learned:\n      target: { selector: '#q' }\n"))
    coverage = ElementCoverage()
    CaseRunner(FakeBrowser(), actor=FakeActor(), coverage=coverage).run(learned)
    assert coverage.report()[0]["missing"] == []

    # Without a coverage tracker the page is never asked for its elements.
    browser = FakeBrowser()
    CaseRunner(browser, actor=FakeActor()).run(load_case(COVERAGE_CASE))
    assert not any(call[0] == "list_interactive_elements" for call in browser.calls)


def test_learned_is_only_allowed_on_ai_steps_and_round_trips():
    case = load_case(
        "id: ai-keep\nname: AI keep\nsteps:\n"
        "  - id: do\n    action: ai\n    instruction: Sign in\n"
        "    learned: { target: { selector: '#login', fallback: [{ text: Login }] } }\n"
    )
    step = case.steps[0]
    assert step.learned is not None and step.learned.target.kind == "selector"
    assert step.to_dict()["learned"] == {"target": {"selector": "#login", "fallback": [{"text": "Login"}]}}
    with pytest.raises(CaseValidationError):
        load_case("id: bad\nname: bad\nsteps:\n  - id: c\n    action: click\n    target: { text: Login }\n    learned: { target: { text: Login } }\n")
    with pytest.raises(CaseValidationError):
        load_case("id: bad\nname: bad\nsteps:\n  - id: a\n    action: ai\n    instruction: Go\n    learned: { selector: '#login' }\n")


def test_ai_step_keeps_the_recorded_actions_but_learns_nothing_when_it_fails():
    browser = FakeBrowser()
    browser.page_actions = [{"kind": "click", "selector": "#login", "tag": "a", "role": "link", "name": "Login"}]
    expected = list(browser.page_actions)
    case = load_case("id: ai-rec\nname: AI rec\nsteps:\n  - id: do\n    action: ai\n    instruction: Sign in\n")
    outcome = CaseRunner(browser, actor=FakeActor(act_ok=False)).run(case)
    assert outcome.report["status"] == "failed"
    assert outcome.steps[0]["result"]["ai"]["actions"] == expected
    assert outcome.steps[0]["result"]["ai"]["learned"] is None
