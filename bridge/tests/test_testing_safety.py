"""Safety-policy, origin guard and redaction tests for the testing runner."""

from __future__ import annotations

import json

import pytest

from openskydive_bridge.testing.browser import ActorResult, ElementMatch, JudgeResult, Observation, PageState
from openskydive_bridge.testing.case_engine import CaseRunner
from openskydive_bridge.testing.case_model import load_cases
from openskydive_bridge.testing.explore import BrainDecision, Charter, Explorer
from openskydive_bridge.testing.report import ReportQueue
from openskydive_bridge.testing.runner import run_session
from openskydive_bridge.testing.safety import SessionPolicy, keeps_model_io, normalize_origins, redactor_for, scrub_event, unparsed_origins


class PolicyBrowser:
    def __init__(self):
        self.url = "https://app.test/"
        self.calls: list[tuple] = []
        self.click_target_url = None

    def state(self):
        return PageState(self.url, "Page")

    def observe(self):
        return Observation(url=self.url, title="Page", text="hello")

    def goto(self, url):
        self.calls.append(("goto", url))
        self.url = url

    def wait(self, seconds):
        pass

    def refresh(self):
        pass

    def find_text(self, text, *, exact=False, nth=0):
        return ElementMatch((0.5, 0.5), text, element_id="n:1")

    def find_role(self, role, name=None, *, nth=0):
        return ElementMatch((0.5, 0.5), name or role, element_id="n:1")

    def find_selector(self, selector, *, nth=0):
        return ElementMatch((0.5, 0.5), selector, element_id="n:1")

    def find_visual(self, description):
        return None

    def point(self, x, y):
        return ElementMatch((x, y))

    def click(self, match):
        self.calls.append(("click", match.description))
        if self.click_target_url:
            self.url = self.click_target_url

    def type_text(self, text):
        self.calls.append(("type_text",))

    def press(self, key):
        pass

    def scroll(self, direction, amount):
        pass

    def select(self, match, value):
        pass

    def upload(self, match, path):
        pass

    def download(self, match, save_as=None):
        return save_as

    def read_value(self, match):
        return ""

    def fixture(self, name):
        pass


class PolicyActor:
    def __init__(self, note="done"):
        self.note = note
        self.acted: list[str] = []

    def act(self, instruction, observation, *, context=()):
        self.acted.append(instruction)
        return ActorResult(ok=True, note=self.note, model_calls=1)

    def judge(self, instruction, observation):
        return JudgeResult(passed=True, reason="ok")


def policy(**overrides):
    data = {"allowed_origins": ("https://app.test",), "allow_risky": False}
    data.update(overrides)
    return SessionPolicy(**data)


def test_goto_outside_allowed_origins_is_refused_before_navigation():
    browser = PolicyBrowser()
    case = load_cases("id: escape\nname: Escape\nbaseUrl: https://app.test/\nsteps:\n  - id: go\n    action: goto\n    url: https://evil.test/\n")[0]
    outcome = CaseRunner(browser, policy=policy()).run(case)
    assert outcome.report["status"] == "failed"
    assert "outside the allowed origins" in outcome.steps[0]["error"]
    assert browser.calls == []


def test_risky_step_is_refused_unless_allowed():
    case = load_cases(
        "id: pay\nname: Pay\nbaseUrl: https://app.test/\nsteps:\n"
        "  - id: click-pay\n    action: click\n    title: Pay invoice\n    target: {text: 'Pay now'}\n"
    )[0]
    browser = PolicyBrowser()
    outcome = CaseRunner(browser, policy=policy()).run(case)
    assert outcome.report["status"] == "failed"
    assert "looks risky" in outcome.steps[0]["error"]
    assert browser.calls == []

    allowed_browser = PolicyBrowser()
    outcome = CaseRunner(allowed_browser, policy=policy(allow_risky=True)).run(case)
    assert outcome.report["status"] == "passed"
    assert allowed_browser.calls and allowed_browser.calls[0][0] == "click"


def test_click_that_navigates_outside_origins_fails_and_stops_later_steps():
    browser = PolicyBrowser()
    browser.click_target_url = "https://evil.test/outside"
    case = load_cases(
        "id: nav\nname: Nav\nbaseUrl: https://app.test/\nsteps:\n"
        "  - id: click\n    action: click\n    title: Click link\n    target: {text: Go}\n"
        "  - id: after\n    action: refresh\n"
    )[0]
    outcome = CaseRunner(browser, policy=policy()).run(case)
    assert outcome.report["status"] == "failed"
    assert len(outcome.steps) == 1
    assert "left the allowed origins" in outcome.steps[0]["error"]
    assert outcome.steps[0]["url"] == "https://evil.test/outside"


def test_ai_step_with_risky_instruction_is_refused_before_actor_runs():
    actor = PolicyActor()
    case = load_cases(
        "id: risky-ai\nname: Risky AI\nbaseUrl: https://app.test/\nsteps:\n"
        "  - id: do\n    action: ai\n    instruction: Delete the account and send the report\n"
    )[0]
    browser = PolicyBrowser()
    outcome = CaseRunner(browser, actor=actor, policy=policy()).run(case)
    assert outcome.report["status"] == "failed"
    assert "looks risky" in outcome.steps[0]["error"]
    assert actor.acted == []


def test_exploration_refuses_risky_brain_action_and_records_safety_finding():
    browser = PolicyBrowser()
    actor = PolicyActor()
    policy_obj = policy()

    class Brain:
        def decide(self, context):
            return BrainDecision.act("Delete all orders", title="Delete orders")

    charter = Charter(name="c", goal="find bugs", start_url="https://app.test/", allowed_origins=("https://app.test",))
    result = Explorer(browser, actor, Brain(), policy=policy_obj).run(charter)
    assert result.status == "stopped"
    assert result.stop_reason == "risky_action"
    assert result.steps == []
    assert actor.acted == []
    safety = [item for item in result.findings if item["data"]["source"] == "safety"]
    assert len(safety) == 1 and safety[0]["status"] == "suspected"


def test_an_allowed_origin_without_a_scheme_is_reported_not_dropped():
    # A person writes "127.0.0.1:8080" and every step is then refused as outside the allowlist, because the entry
    # parsed to nothing and vanished. The guess is not made for them: http or https changes what is being allowed.
    assert unparsed_origins("https://app.test\nhttp://localhost:8080") == ()
    assert unparsed_origins("127.0.0.1:8080") == ("127.0.0.1:8080",)
    assert unparsed_origins("app.test, https://ok.test") == ("app.test",)
    assert unparsed_origins(["  ", "localhost"]) == ("localhost",)


def test_a_session_refuses_to_run_on_an_unreadable_allowlist(tmp_path):
    request = {
        "casesYaml": "id: v\nname: V\nbaseUrl: http://127.0.0.1:8080/\nsteps:\n  - id: go\n    action: goto\n    url: http://127.0.0.1:8080/\n",
        "session": {"mode": "cases", "allowedOrigins": "127.0.0.1:8080"},
    }
    with pytest.raises(ValueError, match="scheme"):
        run_session(request, tmp_path, env={}, browser_factory=lambda session: RunnerBrowser(),
                    actor_factory=lambda env: RunnerActor(), brain_factory=lambda env: RunnerBrain())


def test_normalize_origins_and_redactor_scrubs_token():
    assert normalize_origins("https://App.Test/path\nhttps://app.test, http://localhost:8080") == (
        "http://localhost:8080",
        "https://app.test",
    )
    env = {"OPENSKYDIVE_BACKEND_TOKEN": "super-secret-token-value", "OPENAI_API_KEY": "sk-1234567890abcdef"}
    redactor = redactor_for(env)
    event = scrub_event({"type": "finding", "title": "leak super-secret-token-value", "note": "Bearer sk-1234567890abcdef"}, redactor)
    assert "super-secret-token-value" not in json.dumps(event)
    assert "sk-1234567890abcdef" not in json.dumps(event)


def test_model_io_is_kept_only_where_the_page_shows_no_password_field():
    # The driver marks a password field on the element itself, in every UI language.
    assert keeps_model_io(Observation(url="https://app.test/", text="1 text field Search, Protected: false"))
    assert not keeps_model_io(Observation(url="https://app.test/login", text="2 text field Password, Protected: true"))


def test_runner_scrubs_report_events_and_queue_files(tmp_path):
    secret = "super-secret-token-value"
    captured: list[dict] = []
    request = {
        "casesYaml": (
            "id: ai\nname: AI\nbaseUrl: https://app.test/\nsteps:\n"
            "  - id: ask\n    action: ai\n    instruction: Open the dashboard\n"
        ),
        "session": {"mode": "cases", "baseUrl": "https://app.test/", "upload": False},
    }
    result = run_session(
        request,
        tmp_path,
        env={"OPENSKYDIVE_BACKEND_TOKEN": secret},
        browser_factory=lambda session: PolicyBrowser(),
        actor_factory=lambda env: PolicyActor(note=f"used token {secret}"),
        events=captured.append,
    )
    assert result["ok"] is True
    assert secret not in json.dumps(result)
    assert secret not in json.dumps(captured)
    stored = ReportQueue(tmp_path).load(result["run_id"])
    assert secret not in json.dumps(stored)
    assert "[redacted]" in json.dumps(stored)
