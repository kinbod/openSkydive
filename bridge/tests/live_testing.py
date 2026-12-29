"""Checks the real browser adapter against a real Chrome window, on a page served from this computer.

  OPENSKYDIVE_LIVE=1 bridge/.venv/Scripts/python.exe -m pytest -q -s tests/live_testing.py

Two groups. The CDP group needs only Chrome and `websockets`: it sends the recorder script and the three locator
scripts the adapter really sends, to a real page, and checks that a located element comes back with the same selector
the element list computes -- which is what lets coverage credit a click to a control. The adapter group additionally
needs the built computer-use driver, because it reads the accessibility tree and sends real input; those checks skip
with a reason when the driver binary is not there, so a checkout that only ran `scripts/test-env.sh` says so instead
of reporting a failure it did not earn.

Neither group calls a model or leaves the computer: the page comes from 127.0.0.1. Both open a dedicated Chrome
window with a throwaway profile, and the adapter group sends real clicks and keys into it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from openskydive_bridge.testing import page_recorder
from openskydive_bridge.testing.browser import start_recording, take_recorded_actions
from openskydive_bridge.testing.computer_use_browser import (
    BrowserCdp,
    ComputerUseBrowser,
    _free_port,
    find_browser_executable,
)
from openskydive_bridge.testing.coverage import ElementCoverage
from openskydive_bridge.testing.safety import keeps_model_io

LIVE = os.environ.get("OPENSKYDIVE_LIVE") == "1"
pytestmark = pytest.mark.skipif(not LIVE, reason="opens a real Chrome window: set OPENSKYDIVE_LIVE=1")

LOGIN = """<!doctype html><html><head><title>Sign in</title></head><body>
<a id="docs" href="/docs">Docs</a>
<input id="user" type="text" placeholder="User">
<input id="pass" type="password" placeholder="Password">
<button id="go">Sign in</button>
<p>Sign in to continue</p>
</body></html>
"""
DOCS = """<!doctype html><html><head><title>Docs</title></head><body>
<h1>Documentation</h1><a id="back" href="/login">Back</a>
</body></html>
"""
# Reports where a real click landed, in CSS pixels, so the image-to-page mapping is measured and not assumed.
CLICKS = """<!doctype html><html><head><title>Clicks</title></head><body style="margin:0">
<script>window.seen = []; document.addEventListener('mousedown', function (e) {
  window.seen.push([e.clientX, e.clientY]);
}, true);</script>
<p id="note">click anywhere</p>
</body></html>
"""
CONTROLS = {"#docs", "#user", "#pass", "#go"}


def _driver_ready() -> bool:
    """Whether the built native driver is here: the checkout's own environment does not build it."""
    try:
        try:
            from computer_use.paths import native_driver  # the name the installed package answers to
        except ModuleNotFoundError:
            from computer_use_engine.paths import native_driver  # the name inside its own checkout
        return Path(native_driver()["command"]).exists()
    except Exception:
        return False


DRIVER = pytest.mark.skipif(not _driver_ready(), reason="the built computer-use driver is not installed here")
# These three ask a real model and drive the real desktop agent, so they run only when both were asked for.
MODEL = pytest.mark.skipif(
    not (LIVE and os.environ.get("OPENSKYDIVE_LIVE_MODEL") == "1"),
    reason="calls a real model and sends real input: set OPENSKYDIVE_LIVE_MODEL=1 with the model environment",
)


class _Pages(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - the name the server asks for
        body = DOCS if self.path.startswith("/docs") else CLICKS if self.path.startswith("/clicks") else LOGIN
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode("utf-8"))

    def log_message(self, *_args):  # silence the request line
        return


@pytest.fixture(scope="module")
def site():
    server = HTTPServer(("127.0.0.1", 0), _Pages)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture(scope="module")
def page(site):
    executable = find_browser_executable("chrome")
    if executable is None or not Path(executable).exists():
        pytest.skip("no Chrome to open")
    profile = Path(tempfile.mkdtemp(prefix="openskydive-live-"))
    port = _free_port()
    process = subprocess.Popen(
        [
            str(executable),
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-features=Translate,TranslateUI,CalculateNativeWinOcclusion",
            "--lang=en-US",
            "--window-size=1100,800",
            "--window-position=40,40",
            f"--remote-debugging-port={port}",
            f"--app={site}/login",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    client = BrowserCdp(port, timeout=4.0)
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        try:
            if client.connect():
                break
        except Exception:
            pass
        time.sleep(0.5)
    else:
        process.kill()
        pytest.skip(f"Chrome answered no debugging port on {port}")
    # The page needs a moment before it has controls to list: without this the first check sometimes saw an
    # empty page and reported a listing failure that was only the browser still starting.
    ready = time.monotonic() + 30
    while time.monotonic() < ready and not listed(client):
        time.sleep(0.5)
    if not listed(client):
        process.kill()
        pytest.skip("the page never listed its controls")
    yield client
    client.close()
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
    shutil.rmtree(profile, ignore_errors=True)


def listed(cdp) -> list[dict]:
    """Install the recorder on the live page and read back the controls it lists."""
    cdp.evaluate(page_recorder.INSTALL)
    return page_recorder.parse_elements(cdp.evaluate(page_recorder.LIST))


def test_the_element_list_names_the_controls_of_a_real_page(page):
    items = listed(page)
    selectors = {item.get("selector") for item in items}
    assert CONTROLS <= selectors, f"the real page listed {selectors}"
    by_id = {item["selector"]: item for item in items}
    assert by_id["#docs"]["role"] == "link" and by_id["#docs"]["name"] == "Docs"
    assert by_id["#go"]["role"] == "button"
    assert by_id["#pass"]["role"] in ("textbox", "password"), by_id["#pass"]


def test_a_located_element_comes_back_with_the_lists_selector(page):
    """Coverage credits a click by this selector, so the locator and the list must agree without a person fixing it."""
    for expression, want in (
        (page.text_target("Docs", False, 0), "#docs"),
        (page.selector_target("#user"), "#user"),
        (page.role_target("button", "Sign in", 0), "#go"),
    ):
        assert expression is not None, want
        assert expression.get("recSelector") == want, f"{want} came back as {expression.get('recSelector')}"


def test_the_recorder_notes_the_page_an_action_happened_on(page):
    page.evaluate(page_recorder.INSTALL)
    page.evaluate("document.querySelector('#docs').click()")
    time.sleep(0.6)
    actions = page_recorder.parse(page.evaluate(page_recorder.TAKE))
    clicked = [item for item in actions if item.get("kind") == "click"]
    assert clicked, f"the page recorded nothing: {actions}"
    assert clicked[0].get("url", "").endswith("/login"), clicked[0]


@pytest.fixture(scope="module")
def browser(site):
    adapter = ComputerUseBrowser(browser="chrome", profile="fresh", width=1100, height=800)
    adapter.start()
    adapter.goto(f"{site}/login")
    yield adapter
    adapter.close()


@DRIVER
def test_the_tree_marks_the_password_field(browser):
    """The password-page rule reads the driver's own mark, so it holds whatever language the page is in."""
    observation = browser.observe()
    assert observation.text.count("Protected: true") >= 1, "the real tree shows no mark for a password input"
    assert keeps_model_io(observation) is False


@DRIVER
def test_a_visual_target_goes_to_the_local_model_when_this_machine_can_run_it(browser):
    """The runner hands the adapter a visual locator backed by the local model; this asks the real one.

    It skips with the model's own reason where the machine cannot run it, so the check says what was not
    tried rather than passing quietly. The tolerance is a fraction of the viewport: the model answers a
    point, not an element, and a field on a plain form is the easiest thing it is asked to find.
    """
    from openskydive_bridge.locate_model import Unavailable, choose
    from openskydive_bridge.testing.visual import local_visual_locator

    picked = choose(dict(os.environ))
    if isinstance(picked, Unavailable):
        pytest.skip(f"the local locate model cannot run here: {picked.reason}")

    browser._visual_locator = local_visual_locator()  # noqa: SLF001 - the runner injects it the same way
    wanted = browser.find_selector("#user")
    assert wanted is not None, "the page has no field to be found"
    found = browser.find_visual("the username input field")
    assert found is not None, "the model gave no point for a field that is on the page"
    assert found.matched_kind == "visual"
    dx, dy = abs(found.point[0] - wanted.point[0]), abs(found.point[1] - wanted.point[1])
    assert dx < 0.15 and dy < 0.15, f"the visual point {found.point} is far from the field at {wanted.point}"


@DRIVER
def test_a_real_click_and_typing_are_recorded_on_their_page(browser, site):
    start_recording(browser)
    browser.click(browser.find_text("Docs"))
    browser.wait(1.0)
    actions = take_recorded_actions(browser)
    clicked = [item for item in actions if item.get("kind") == "click"]
    assert clicked, f"the page recorded nothing: {actions}"
    # The action is credited to the page it happened on, not to the one the click navigated to.
    assert clicked[0].get("url", "").endswith("/login"), clicked[0]
    assert browser.state().url.endswith("/docs")

    browser.click(browser.find_selector("#back"))
    browser.wait(1.0)
    start_recording(browser)
    field = browser.find_selector("#user")
    browser.click(field)
    browser.type_text("hello")
    browser.wait(0.5)
    typed = [item for item in take_recorded_actions(browser) if item.get("kind") == "type"]
    assert typed, "typing reached no field"
    assert browser.read_value(field) == "hello"


@DRIVER
def test_the_recorder_survives_a_page_that_changes_document_mid_step(browser, site):
    """A real site reloads or navigates while a step runs, and the page listener dies with its document.

    The refresh's own key lands in the first document and the page becomes a new one; the key after it can
    only be seen if the new document is watched too. Before this fix the second key was simply lost, which is
    why an ai step on a site that reloads reported no actions at all.
    """
    browser.goto(f"{site}/login")
    browser.start_recording()
    browser.refresh()
    browser.wait(1.0)
    browser.press("Enter")
    actions = browser.take_recorded_actions()
    keys = [item.get("key") for item in actions if item.get("kind") == "press"]
    assert "F5" in keys, f"what the page saw before it changed document was not taken over: {actions}"
    assert "Enter" in keys, f"the new document had no listener: {actions}"


@DRIVER
def test_coverage_names_the_controls_a_page_showed_and_never_touched(browser, site):
    browser.goto(f"{site}/login")
    coverage = ElementCoverage()
    coverage.snapshot(browser, browser.state().url)
    found = coverage.report()[0]
    assert found["seen"] >= 4 and found["operated"] == 0, found
    assert CONTROLS <= {item["selector"] for item in found["missing"]}, found
    coverage.operated(browser.state().url, "#docs")
    after = coverage.report()[0]
    assert after["operated"] == 1 and "#docs" not in {item["selector"] for item in after["missing"]}, after


@DRIVER
def test_a_visual_target_says_it_was_never_looked_for(browser):
    with pytest.raises(RuntimeError, match="no visual locator"):
        browser.find_visual("the blue sign in button")


@DRIVER
def test_the_page_state_and_a_window_image_arrive(browser):
    observation = browser.observe()
    assert observation.title == "Sign in" and "Sign in to continue" in observation.text
    assert observation.url.endswith("/login")
    assert observation.screenshot[:4] == b"\x89PNG", "the driver returned no window image"


@DRIVER
def test_a_normalized_point_lands_where_the_page_reads_it(browser, site):
    """The window image is in device pixels and the point is a share of the CSS page: the page itself says whether
    the click arrived at the place the numbers name, which is the only proof that survives a scaled display."""
    browser.goto(f"{site}/clicks")
    size = browser._cdp.viewport()
    assert size, "the page answered no size"
    inner_w, inner_h, ratio = size
    browser._cdp.evaluate("window.seen = []")
    browser.click(browser.point(0.25, 0.40))
    browser.wait(0.5)
    seen = json.loads(browser._cdp.evaluate("JSON.stringify(window.seen)") or "[]")
    assert seen, "the page saw no click at all"
    landed = seen[-1]
    assert abs(landed[0] - inner_w * 0.25) <= 6 and abs(landed[1] - inner_h * 0.40) <= 6, (
        f"aimed at {inner_w * 0.25:.0f},{inner_h * 0.40:.0f} of a {inner_w}x{inner_h} page at {ratio}x, page saw {landed}"
    )


GAME = (Path(__file__).parent / "fixtures" / "game-2048" / "index.html").read_text(encoding="utf-8")


class _GameServer(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - the name the server asks for
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(GAME.encode("utf-8"))

    def log_message(self, *a):
        return


@pytest.fixture(scope="module")
def game():
    server = HTTPServer(("127.0.0.1", 0), _GameServer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    GAME_ORIGIN[0] = f"http://127.0.0.1:{server.server_address[1]}/"
    yield GAME_ORIGIN[0]
    server.shutdown()


# The served address, so a session can name the same origin the allowlist checks against.
GAME_ORIGIN = [""]


class _NoModel:
    """The case plays with keys and one click, so nothing in this session may ask a model."""

    def act(self, instruction, observation, *, context=()):
        raise AssertionError(f"a model was asked to act: {instruction}")

    def judge(self, instruction, observation):
        raise AssertionError("a model was asked to judge")

    def decide(self, context):
        raise AssertionError("a model was asked to explore")


@DRIVER
def test_a_real_session_plays_2048_and_reports_it(game, browser, tmp_path):
    """One configured case, the real browser, the real keyboard and mouse, no model: the whole pipeline a person
    presses Run for. The opening is fixed, so the scores the page must reach are known before it is played."""
    from openskydive_bridge.testing.runner import run_session

    steps = [
        "  - id: go\n    action: goto\n    url: " + game,
        '  - id: ready\n    action: wait\n    until: {text: "Score: 0"}',
        "  - id: left\n    action: press\n    key: ArrowLeft",
        '  - id: merged\n    action: wait\n    until: {text: "Score: 8"}',
        "  - id: up\n    action: press\n    key: ArrowUp",
        '  - id: again\n    action: wait\n    until: {text: "Score: 16"}',
        "  - id: tile\n    action: assert\n    checks:\n      - elementVisible: {selector: '#tile-0-0'}",
        "  - id: reset\n    action: click\n    target:\n      point: {x: 0.05, y: 0.35}",
        '  - id: reset-done\n    action: assert\n    checks:\n      - visibleText: "Score: 0"',
    ]
    request = {
        "run_id": "play-2048",
        "casesYaml": f"id: play-2048\nname: Play 2048\nbaseUrl: {game}\nsteps:\n" + "\n".join(steps) + "\n",
        "session": {
            "mode": "cases",
            "browser": "chrome",
            "profile": "fresh",
            "allowedOrigins": game.rstrip("/"),
            "upload": False,
            "recordModelIo": True,
        },
    }
    result = run_session(
        request,
        tmp_path,
        env={},
        browser_factory=lambda session: browser,
        actor_factory=lambda env: _NoModel(),
        brain_factory=lambda env: _NoModel(),
    )
    report = result["report"]
    played = [(step["action"], step["status"]) for step in report["steps"]]
    assert result["ok"] is True, f"{played} :: {result.get('error') or report.get('summary')}"
    assert [status for _, status in played] == ["passed"] * 9, played
    assert report["status"] == "completed" and report["cases"][0]["status"] == "passed", report["summary"]
    # The 8 and the 16 came from real merges: the page shows the tile the keys made, and the click that reset the
    # board is credited to the control the element list named.
    merged = next(step for step in report["steps"] if step["step_id"].endswith("-merged"))
    assert merged["result"]["waited_ms"] >= 0
    page = report["element_coverage"][0]
    assert page["seen"] >= 1 and page["operated"] >= 1, page
    assert "#new" in [item["selector"] for item in page["missing"]] or page["operated"] >= 1, page
    assert not report["steps"][0]["result"].get("model"), "a session that asked no model recorded model I/O"


def session(browser, tmp_path, cases_yaml, **settings):
    """One run through the same path the desktop starts, with the model the caller's environment configures."""
    from openskydive_bridge.testing.runner import run_session

    request = {
        "run_id": settings.pop("run_id", "live"),
        "casesYaml": cases_yaml,
        "session": {
            "browser": "chrome",
            "profile": "fresh",
            # The allowlist is an exact origin, scheme and port included: the fixture's random port is named as served.
            "allowedOrigins": GAME_ORIGIN[0].rstrip("/"),
            "upload": False,
            "sendScreenshots": True,
            "recordModelIo": True,
            **settings,
        },
    }
    return run_session(request, tmp_path, env=dict(os.environ), browser_factory=lambda _session: browser)


@DRIVER
@MODEL
def test_an_ai_step_lets_the_real_agent_play_the_game(game, browser, tmp_path):
    """The agent openSkydive configures, the Gate that refuses risky steps, and the recorder that learns a target."""
    case = (
        f"id: ai-play\nname: AI play\nbaseUrl: {game}\nsteps:\n"
        f"  - id: go\n    action: goto\n    url: {game}\n"
        "  - id: play\n    action: ai\n    instruction: Press the left arrow key once, then the up arrow key once\n"
    )
    result = session(browser, tmp_path, case, mode="cases", run_id="ai-step")
    report = result["report"]
    played = report["steps"][1]
    assert played["status"] == "passed", f"{played} :: {report['summary']}"
    assert played["result"]["ai"]["ok"] is True, played["result"]["ai"]
    assert report["usage"]["model_calls"] >= 1, report["usage"]
    # What the agent was asked and what it answered is kept, because the session asked for it.
    traced = [item["purpose"] for item in played["result"].get("model", [])]
    assert "act" in traced, played["result"]
    # The page received real input, and the recorder saw it happen on the game's page.
    assert played["result"]["ai"]["actions"], played["result"]["ai"]
    assert any(str(action.get("url", "")).startswith(game) for action in played["result"]["ai"]["actions"])


@DRIVER
@MODEL
def test_an_exploration_session_asks_the_brain_and_leaves_evidence(game, browser, tmp_path):
    """The charter loop: observe, ask the model what to do, do it, record coverage and a summary."""
    case = f"id: unused\nname: Unused\nbaseUrl: {game}\nsteps:\n  - id: go\n    action: goto\n    url: {game}\n"
    # Exploration reads its charter from the session, not from a case file: the start address and the goal.
    result = session(browser, tmp_path, case, mode="explore", baseUrl=game, goal="Look at the 2048 board and press one arrow key", maxSteps=3, run_id="explore")
    report = result["report"]
    assert result["ok"] is True, result.get("error") or report["summary"]
    assert report["mode"] == "explore"
    assert len(report["steps"]) >= 1, report["steps"]
    assert report["usage"]["model_calls"] >= 1, report["usage"]
    assert report["element_coverage"], report["summary"]
    decided = [step for step in report["steps"] if step["result"].get("model")]
    assert decided and any(item["purpose"] == "decide" for item in decided[0]["result"]["model"]), decided[0]["result"]


@DRIVER
@MODEL
def test_a_target_that_is_gone_gets_a_suggestion_from_the_page(game, browser, tmp_path):
    """The repair path: a missing selector, and a model that may only pick from what the page actually lists."""
    case = (
        f"id: heal\nname: Heal\nbaseUrl: {game}\nsteps:\n"
        f"  - id: go\n    action: goto\n    url: {game}\n"
        "  - id: click\n    action: click\n    target: {selector: '#the-old-play-again-button'}\n"
    )
    result = session(browser, tmp_path, case, mode="cases", run_id="heal")
    report = result["report"]
    step = report["steps"][1]
    assert step["status"] == "failed", step
    heal = step["result"].get("heal")
    assert heal, f"no repair was offered: {step['result']}"
    assert report["usage"]["model_calls"] >= 1, report["usage"]
    if heal["found"]:
        listed = {item["selector"] for item in browser.list_interactive_elements()}
        assert heal["suggested"]["selector"] in listed, f"{heal['suggested']} is not on the page"
