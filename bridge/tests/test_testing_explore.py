"""Tests for free exploratory testing with a scripted brain and fake real-GUI browser."""

from __future__ import annotations

from openskydive_bridge.testing.browser import ActorResult, ElementMatch, JudgeResult, ModelTrace, Observation, PageState
from openskydive_bridge.testing.coverage import ElementCoverage
from openskydive_bridge.testing.explore import BrainDecision, Budget, Charter, Explorer
from openskydive_bridge.testing.report import LocalArtifactStore


class ExploreBrowser:
    def __init__(self, pages=None):
        self.pages = pages or {
            "https://app.test/": {"title": "Home", "text": "hello", "console": (), "network": ()},
            "https://app.test/settings": {"title": "Settings", "text": "settings", "console": ("Uncaught TypeError: boom",), "network": ("GET /api/user 500",)},
            "https://elsewhere.test/": {"title": "Elsewhere", "text": "outside", "console": (), "network": ()},
        }
        self.current = "https://app.test/"
        self.calls: list[tuple] = []
        self.typed: list[str] = []

    def state(self):
        return PageState(self.current, self.pages.get(self.current, {}).get("title", ""))

    def observe(self):
        page = self.pages.get(self.current, {})
        return Observation(
            url=self.current,
            title=page.get("title", ""),
            text=page.get("text", ""),
            screenshot=b"\x89PNG\r\n\x1a\nshot",
            console_errors=tuple(page.get("console", ())),
            network_errors=tuple(page.get("network", ())),
        )

    def goto(self, url):
        self.calls.append(("goto", url))
        self.current = url

    def wait(self, seconds):
        self.calls.append(("wait", seconds))

    def refresh(self):
        self.calls.append(("refresh",))

    # Interactive elements and the page-action recorder; the real adapter does both through CDP.
    def list_interactive_elements(self):
        self.calls.append(("list_interactive_elements",))
        return [
            {"selector": item["selector"], "tag": "a", "role": item.get("role"), "name": item.get("name")}
            for item in self.pages.get(self.current, {}).get("elements", [])
            if item.get("selector")
        ]

    def start_recording(self):
        self.calls.append(("start_recording",))

    def take_recorded_actions(self):
        actions, self.page_actions = getattr(self, "page_actions", []), []
        return actions

    def _find(self, **match):
        for element in self.pages.get(self.current, {}).get("elements", []):
            if all(element.get(key) == value for key, value in match.items()):
                return ElementMatch(point=element.get("point", (0.5, 0.5)), description=element.get("text", ""))
        return None

    def find_text(self, text, *, exact=False, nth=0):
        return self._find(text=text)

    def find_role(self, role, name=None, *, nth=0):
        return self._find(role=role, name=name)

    def find_selector(self, selector, *, nth=0):
        return self._find(selector=selector)

    def find_visual(self, description):
        return self._find(visual=description)

    def point(self, x, y):
        return ElementMatch(point=(x, y))

    def click(self, match):
        self.calls.append(("click", match.point))

    def type_text(self, text):
        self.typed.append(text)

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


class ScriptedBrain:
    def __init__(self, decisions, *, calls=1, cost=0.0):
        self.decisions = list(decisions)
        self.calls = calls
        self.cost = cost
        self.contexts = []

    def decide(self, context):
        self.contexts.append(context)
        decision = self.decisions.pop(0) if self.decisions else BrainDecision.finish("done")
        return BrainDecision(
            kind=decision.kind,
            instruction=decision.instruction,
            title=decision.title,
            summary=decision.summary,
            expected=decision.expected,
            actual=decision.actual,
            severity=decision.severity,
            confidence=decision.confidence,
            model_calls=self.calls,
            cost_usd=self.cost,
        )


class ScriptedActor:
    def __init__(self, browser, moves=None, *, ok=True, calls=1, cost=0.0):
        self.browser = browser
        self.moves = dict(moves or {})
        self.ok = ok
        self.calls = calls
        self.cost = cost
        self.seen: list[str] = []

    def act(self, instruction, observation, *, context=()):
        self.seen.append(instruction)
        if instruction in self.moves:
            self.browser.current = self.moves[instruction]
        return ActorResult(ok=self.ok, note="acted", model_calls=self.calls, cost_usd=self.cost)

    def judge(self, instruction, observation):
        return JudgeResult(passed=True, reason="ok", model_calls=self.calls, cost_usd=self.cost)


def charter(**overrides):
    data = {
        "name": "Settings exploration",
        "goal": "Find bugs in settings",
        "startUrl": "https://app.test/",
        "allowedOrigins": ["https://app.test"],
        "budget": {"maxSeconds": 60, "maxSteps": 5, "maxModelCalls": 20, "maxCostUsd": 5},
    }
    data.update(overrides)
    return Charter.from_dict(data)


def test_exploration_records_steps_console_and_network_findings_with_evidence(tmp_path):
    browser = ExploreBrowser()
    actor = ScriptedActor(browser, {"open settings": "https://app.test/settings"}, calls=1, cost=0.01)
    brain = ScriptedBrain(
        [
            BrainDecision.act("open settings", title="Open settings"),
            BrainDecision.finding("Save button misaligned", expected="aligned", actual="3px off", severity="low", confidence=0.7),
            BrainDecision.finish("Explored settings"),
        ],
        calls=1,
        cost=0.001,
    )
    store = LocalArtifactStore(tmp_path, "run-1")
    events: list[dict] = []
    explorer = Explorer(browser, actor, brain, artifacts=store, events=events.append, clock=lambda: 0.0)

    result = explorer.run(charter())

    assert result.status == "completed"
    assert result.stop_reason == "finished"
    assert result.summary == "Explored settings"
    assert len(result.steps) == 1
    assert result.steps[0]["step_id"] == "explore-1"
    assert result.steps[0]["title"] == "Open settings"
    assert result.steps[0]["status"] == "passed"
    assert result.steps[0]["url"] == "https://app.test/settings"
    titles = [finding["title"] for finding in result.findings]
    assert any("Console error" in title for title in titles)
    assert any("Network error" in title for title in titles)
    assert "Save button misaligned" in titles
    assert result.findings[-1]["data"]["source"] == "ai"
    assert all(finding["status"] == "suspected" for finding in result.findings)
    assert all(finding["data"]["artifact_ids"] for finding in result.findings)
    assert len(store.manifest()) == len(result.findings)
    assert result.coverage == ["https://app.test/", "https://app.test/settings"]
    assert result.usage == {"model_calls": 4, "cost_usd": 0.013}
    # Page text reaches the brain as plain observation data.
    assert brain.contexts[0].observation.text == "hello"
    assert "settings" in brain.contexts[1].observation.text


def test_exploration_nudges_then_stops_when_the_brain_repeats_the_same_action():
    browser = ExploreBrowser()
    actor = ScriptedActor(browser)  # no moves: whatever the brain does, the page stays the same
    brain = ScriptedBrain([BrainDecision.act("click the login button", title="Click login")] * 6)
    events: list[dict] = []
    explorer = Explorer(browser, actor, brain, events=events.append, clock=lambda: 0.0)

    result = explorer.run(charter())

    assert result.status == "completed"
    assert result.stop_reason == "loop"
    assert len(result.steps) == 3
    # The second identical step went out without a hint; the third decision was told to change course.
    assert brain.contexts[1].hint == ""
    assert "already done" in brain.contexts[2].hint
    assert [event for event in events if event["type"] == "explore_loop"] == [
        {"type": "explore_loop", "instruction": "click the login button", "repeats": 3}
    ]
    assert "repeated" in result.summary


def test_exploration_does_not_treat_a_repeated_action_that_changes_the_page_as_a_loop():
    class ListingActor(ScriptedActor):
        """Every action adds a row to the page: same instruction, new content each time."""

        def act(self, instruction, observation, *, context=()):
            self.seen.append(instruction)
            page = self.browser.pages[self.browser.current]
            page["text"] = page.get("text", "") + f" row {len(self.seen)}"
            return ActorResult(ok=True, note="acted", model_calls=0, cost_usd=0.0)

    browser = ExploreBrowser()
    actor = ListingActor(browser)
    brain = ScriptedBrain([BrainDecision.act("click next", title="Next")] * 6)
    events: list[dict] = []
    explorer = Explorer(browser, actor, brain, events=events.append, clock=lambda: 0.0)

    result = explorer.run(charter())

    assert result.stop_reason == "max_steps"
    assert len(result.steps) == 5
    assert all(context.hint == "" for context in brain.contexts)
    assert not any(event["type"] == "explore_loop" for event in events)


def test_exploration_records_model_io_per_step_only_when_asked():
    class TracingBrain(ScriptedBrain):
        def decide(self, context):
            decision = super().decide(context)
            return BrainDecision(kind=decision.kind, instruction=decision.instruction, title=decision.title, summary=decision.summary, model_calls=1,
                                 trace=ModelTrace(purpose="decide", prompt=f"goal: {context.charter.goal}", response=decision.kind, model="test-model"))

    class TracingActor(ScriptedActor):
        def act(self, instruction, observation, *, context=()):
            self.seen.append(instruction)
            return ActorResult(ok=True, note="acted", model_calls=1, trace=ModelTrace(purpose="act", prompt=instruction, response="acted", model="test-model"))

    def run(**options):
        browser = ExploreBrowser()
        brain = TracingBrain([BrainDecision.act("open settings", title="Open settings"), BrainDecision.finish("done")])
        result = Explorer(browser, TracingActor(browser), brain, **options).run(charter())
        return result.steps[0]["result"]

    model = run(record_model_io=True)["model"]
    assert [item["purpose"] for item in model] == ["decide", "act"]
    assert model[0]["prompt"] == "goal: Find bugs in settings"
    assert model[1]["response"] == "acted"
    assert "model" not in run()


def test_exploration_keeps_no_model_io_on_a_page_that_shows_a_password_field():
    class TracingBrain(ScriptedBrain):
        def decide(self, context):
            decision = super().decide(context)
            return BrainDecision(kind=decision.kind, instruction=decision.instruction, title=decision.title, summary=decision.summary, model_calls=1,
                                 trace=ModelTrace(purpose="decide", prompt="sign in", response=decision.kind, model="test-model"))

    class TracingActor(ScriptedActor):
        def act(self, instruction, observation, *, context=()):
            self.seen.append(instruction)
            return ActorResult(ok=True, note="acted", model_calls=1, trace=ModelTrace(purpose="act", prompt=instruction, response="acted", model="test-model"))

    pages = {"https://app.test/": {"title": "Login", "text": "1 text field Password, Protected: true", "console": (), "network": ()}}
    browser = ExploreBrowser(pages=pages)
    actor = TracingActor(browser)
    brain = TracingBrain([BrainDecision.act("sign in", title="Sign in"), BrainDecision.finish("done")])
    result = Explorer(browser, actor, brain, record_model_io=True).run(charter())
    # The brain was asked and the actor ran; only their words are kept out of the report.
    assert actor.seen == ["sign in"]
    assert "model" not in result.steps[0]["result"]
    assert result.usage["model_calls"] >= 2


def test_exploration_tracks_element_coverage_and_what_each_step_operated():
    pages = {
        "https://app.test/": {
            "title": "Home",
            "text": "hello",
            "elements": [
                {"selector": "#settings", "role": "link", "name": "Settings", "point": (0.5, 0.5)},
                {"selector": "#help", "role": "link", "name": "Help", "point": (0.5, 0.5)},
            ],
        },
    }
    browser = ExploreBrowser(pages)
    browser.page_actions = [{"kind": "click", "selector": "#settings", "url": "https://app.test/"}]
    brain = ScriptedBrain([BrainDecision.act("open settings", title="Open settings"), BrainDecision.finish("done")])
    coverage = ElementCoverage()
    result = Explorer(browser, ScriptedActor(browser), brain, coverage=coverage).run(charter())
    # The page's own record of the step is evidence in the report and marks the control as exercised.
    assert result.steps[0]["result"]["actions"] == [{"kind": "click", "selector": "#settings", "url": "https://app.test/"}]
    assert coverage.report() == [
        {"url": "https://app.test/", "seen": 2, "operated": 1, "missing": [{"selector": "#help", "tag": "a", "role": "link", "name": "Help"}]}
    ]
    assert ("start_recording",) in browser.calls

    # Without a coverage tracker the explorer does not list elements or record page actions.
    browser = ExploreBrowser(pages)
    Explorer(browser, ScriptedActor(browser), ScriptedBrain([BrainDecision.finish("done")])).run(charter())
    assert not any(call[0] in ("list_interactive_elements", "start_recording") for call in browser.calls)


def test_exploration_budget_stops_and_never_issues_more_actions():
    browser = ExploreBrowser()
    actor = ScriptedActor(browser, calls=1)
    brain = ScriptedBrain([BrainDecision.act(f"step {n}") for n in range(10)], calls=1)
    explorer = Explorer(browser, actor, brain, clock=lambda: 0.0)
    result = explorer.run(charter(budget={"maxSteps": 2, "maxSeconds": 60, "maxModelCalls": 20, "maxCostUsd": 5}))
    assert result.stop_reason == "max_steps"
    assert len(result.steps) == 2
    assert "step budget" in result.summary


def test_exploration_stops_when_leaving_allowed_origins_and_records_safety_finding():
    browser = ExploreBrowser()
    actor = ScriptedActor(browser, {"go away": "https://elsewhere.test/"}, calls=1)
    brain = ScriptedBrain([BrainDecision.act("go away", title="Go away"), BrainDecision.act("should not run")], calls=1)
    explorer = Explorer(browser, actor, brain, clock=lambda: 0.0)
    result = explorer.run(charter())
    assert result.status == "stopped"
    assert result.stop_reason == "outside_allowed_origins"
    assert len(result.steps) == 1
    assert actor.seen == ["go away"]
    safety = [finding for finding in result.findings if finding["data"]["source"] == "safety"]
    assert len(safety) == 1
    assert safety[0]["severity"] == "high"


def test_exploration_rejects_start_url_outside_origins_without_navigation():
    browser = ExploreBrowser()
    actor = ScriptedActor(browser)
    brain = ScriptedBrain([])
    explorer = Explorer(browser, actor, brain, clock=lambda: 0.0)
    result = explorer.run(charter(startUrl="https://elsewhere.test/"))
    assert result.status == "failed"
    assert result.stop_reason == "outside_allowed_origins"
    assert browser.calls == []


def test_exploration_respects_time_and_model_call_budgets():
    now = [0.0]

    def clock():
        return now[0]

    browser = ExploreBrowser()
    actor = ScriptedActor(browser, {"slow": "https://app.test/"}, calls=5)
    brain = ScriptedBrain([BrainDecision.act("slow"), BrainDecision.act("again")], calls=1, cost=0.5)
    explorer = Explorer(browser, actor, brain, clock=clock)
    # Each iteration advances the clock by 4 seconds.
    original = actor.act

    def act(instruction, observation, *, context=()):
        now[0] += 4
        return original(instruction, observation, context=context)

    actor.act = act  # type: ignore[method-assign]
    result = explorer.run(charter(budget={"maxSteps": 10, "maxSeconds": 3, "maxModelCalls": 50, "maxCostUsd": 5}))
    assert result.stop_reason == "max_seconds"
    assert len(result.steps) == 1

    browser2 = ExploreBrowser()
    actor2 = ScriptedActor(browser2, calls=5)
    brain2 = ScriptedBrain([BrainDecision.act("one"), BrainDecision.act("two")], calls=1, cost=0.5)
    result2 = Explorer(browser2, actor2, brain2, clock=lambda: 0.0).run(
        charter(budget={"maxSteps": 10, "maxSeconds": 60, "maxModelCalls": 4, "maxCostUsd": 5})
    )
    assert result2.stop_reason == "max_model_calls"
    assert len(result2.steps) == 1
    assert result2.usage["model_calls"] == 6  # the overshooting call is still recorded


def test_brain_sees_the_screenshot_only_when_the_explorer_is_asked_to_send_it():
    def run(**options):
        browser = ExploreBrowser()
        brain = ScriptedBrain([BrainDecision.finish("done")])
        Explorer(browser, ScriptedActor(browser), brain, **options).run(charter())
        return brain.contexts[0].observation.screenshot

    assert run() == b""
    assert run(include_screenshots=True) == b"\x89PNG\r\n\x1a\nshot"
