[← openSkydive](../README.md) · [All guides](README.md)

# AI Web testing

This fork adds a desktop AI web-testing workspace on top of openSkydive's real-GUI agent. It supports two
modes that share the same browser, safety checks, evidence and report format:

- **Configured cases**: YAML or form-edited cases with deterministic and AI steps, explicit assertions, and
  per-step locators chosen from `text`, `role`, `selector`, `visual` or `point` (including optional fallback
  locators).
- **Free exploration**: a charter-driven agent explores a site through real browser GUI actions, records
  coverage, detects objective anomalies (console/network errors) and AI-reported findings, and attaches
  screenshots as evidence.

The desktop window is opened from the tray menu (**Testing…**) or with the Tauri command `open_testing`. Its
view is `index.html?view=testing` (source: `src/testing/`). Cases and session settings are saved locally; YAML
can be imported/exported. The backend stores reports and evidence (PostgreSQL + S3-compatible object storage).

This page is the development document: what exists, how the pieces are wired and what has been verified. To use
the feature, read the [operation manual](testing-guide.md) (中文：[操作手册](testing-guide.zh-CN.md)) — the first
run, the case editor, session settings, the command line and the report.

## What is implemented now

| Area | Location | Status |
| --- | --- | --- |
| Case model, YAML validation/serialization, locators, assertions | `src/testing/caseModel.ts`, `bridge/openskydive_bridge/testing/case_model.py` | Implemented and tested |
| Real-GUI case engine and exploration loop (adapter interfaces) | `bridge/openskydive_bridge/testing/case_engine.py`, `explore.py`, `browser.py`, `locators.py` | Implemented; unit-tested with fake adapters, and the same engine drives a real browser in `bridge/tests/live_testing.py` |
| Evidence store, report builder, local queue, idempotent uploader | `bridge/openskydive_bridge/testing/report.py`, CLI `python -m openskydive_bridge.testing` | Implemented and tested |
| Minimal backend (FastAPI + PostgreSQL + S3/MinIO) | `backend/` | Implemented and tested (SQLite/local storage in tests) |
| Desktop testing window: case editor (form/YAML), session setup, report/finding review, live run result | `src/testing/testingView.ts`, tray item, `open_testing` window command | Implemented and tested |
| Real browser GUI adapter (Computer SDK, dedicated Chrome/Edge app-mode window, accessibility tree + read-only CDP, console/network, file inputs) | `bridge/openskydive_bridge/testing/computer_use_browser.py`, `bridge/tests/live_testing.py` | Implemented and checked against a real Chrome on a scaled display: the element list, the selector a locator returns, the page recorder, the driver's password mark, a real click that navigates, real typing read back, and a point that lands where the page reads it. Needs the built computer-use driver (`scripts/setup-agent.ps1`); without it those checks skip with a reason |
| AI actor (existing openSkydive agent + Gate safety policy) and exploration brain (OpenAI-compatible chat completions, screenshot + page text) | `bridge/openskydive_bridge/testing/actor.py`, `bridge/tests/live_testing.py` | Implemented; unit-tested with a fake agent and mocked HTTP, and run against a real model: an `ai` step played the game through the configured desktop agent, an exploration session looped observe-decide-act, a visual check judged a real screenshot, and a missing target got a suggestion drawn only from the page's own elements |
| Session runner + Tauri commands (`start_testing_session`, `upload_testing_reports`) | `bridge/openskydive_bridge/testing/runner.py`, `src-tauri/src/app.rs`, `src/main.ts` | Wired end-to-end: UI → Rust → bridge runner → local queue → backend upload |
| Checks across that boundary: the desktop's command line, request file and report, and the window on a test X server | `src-tauri/tests/testing_bridge.rs`, `qa/linux-smoke/testing_window.py` | Implemented and run in CI (`core`, `core-windows`, `ui-linux-smoke`) |
| Live progress events, their protocol file and their rendering | `protocol/testing.jsonl`, `describeTestingEvent` in `src/testing/testingView.ts` | Implemented; both sides are checked against the file |

The Python engine stays adapter-based: `BrowserApp` performs real browser GUI operations and `AiActor`
performs free-form instructions/visual judgments. `ComputerUseBrowser` backs `BrowserApp` with the real
`computer_use.Computer` SDK in a dedicated Chrome/Edge window; `text`/`role` locators resolve through the
accessibility tree and click/type through real input, `selector` uses an optional read-only CDP connection for
the element's viewport coordinates (then a real GUI click), and `visual` takes an injected `visual_locator`
callback. The shipped runner injects one backed by the local locate model (`testing/visual.py`): the same backend
and the same confidence floor as the agent's `locate` tool, picked and loaded at the first visual lookup so a
session that uses none pays nothing. Where that model cannot run, the step fails with the reason in its locator
attempts (rather than as a button nobody looked for), and the case editor says a visual target needs the optional
local model, so a fallback locator is what makes such a step work without it. The viewport point is scaled into the window image
before the click, because the image arrives in device pixels while the page reports CSS ones: on a 200% display that
is a factor of two, and the mapping was measured from a real page rather than assumed. File inputs can be set through read-only CDP
when the step uses a `selector` locator; native file pickers otherwise raise a clear error. Downloads are picked
from the test profile's `Downloads` folder. `BridgeAgentActor` runs the configured openSkydive agent with a Gate
policy that refuses steps needing confirmation in automated mode; `ChatCompletionsBrain` talks to an
OpenAI-compatible provider for free exploration (Anthropic/Google/ChatGPT native APIs need a different brain
adapter).

On run, the desktop sends the request (including `casesYaml`, session settings and backend token) to the
`start_testing_session` Tauri command. Rust writes the request without the token to the testing queue, starts
`python -m openskydive_bridge.testing run` with the bridge's model environment plus the token only in the child
environment, and streams progress events (`testing-event`) to the window while returning the JSON result (report,
findings, upload status). A token entered in the window is stored in the system keychain and reused when the
field is left blank. When upload is enabled and a token is available, the runner uploads artifacts then the
report and marks the local queue entry uploaded; failed uploads stay pending for `upload_testing_reports`.

The events and their fields are the ones `protocol/testing.jsonl` lists. Two tests keep that file from drifting:
the bridge's fail when the code emits an event the file does not describe, and the view's fail when the file
describes an event the window would show as a bare name. `run_stopped` is the one line the core adds itself, when
it ends the runner process.

## Configured case YAML

```yaml
version: 1
id: login-flow
name: Login flow
baseUrl: https://staging.example.test
tags: [smoke]
priority: P1
variables:
  user: tester
steps:
  - id: open
    action: goto
    url: /
  - id: login
    action: click
    target:
      text: Login
      fallback:
        - role: link
          name: Login
        - selector: "#login"
  - id: sign-in
    action: ai
    instruction: Sign in as {{user}}
  - id: type-user
    action: type
    target:
      selector: "#q"
    text: "{{user}}"
  - id: check
    action: assert
    checks:
      - url: { contains: /login }
      - visibleText: Sign in
      - elementVisible: { role: button, name: Sign in }
      - aiVisual: "the sign in button is green"
teardown:
  - id: cleanup
    action: fixture
    name: reset_test_data
```

Actions: `goto`, `wait`, `refresh`, `click`, `type`, `press`, `scroll`, `select`, `upload`, `download`, `ai`,
`assert`, `fixture`. Locator types: `text` (optional `exact`, `nth`), `role` (+ optional `name`), `selector`,
`visual`, `point` (`{x, y}` normalized 0..1). Each locator may have a `fallback` list. Checks: `url`, `title`
(string or `{equals|contains|regex}`), `visibleText`/`textVisible`, `elementVisible`, `elementValue`,
`aiVisual`. A `visibleText` check looks for the words a person can see: it reads the accessibility tree first and,
when the tree leaves a word out (Chrome does not carry a bare `<label>`), the rendered page after, and the report
says which of the two found it. Without `exact: true` the match ignores case, because CSS can show "Score" as
"SCORE"; the text locator has always worked that way. Checks belong on `assert` steps only: a case with `checks` on any other step is rejected when it is
loaded, because such a check would run after the step's action had already been sent, and a retry would send it
again. Put the check on an `assert` step after the action instead.

A `wait` step either sleeps a fixed `seconds` or, with `until`, polls the browser every 250 ms until every
condition holds: `url` (a string or `{equals|contains|regex}`), `text` (visible text) and `selector` (an element
exists). It fails when the step's `timeout` runs out (default 10 s). Any step may set `retries`; a failed step is
run again up to that many times, each retry emits a `step_retry` event, and the report records `attempts` and
`flaky: true` when a step only passed on a later attempt.

```yaml
  - id: wait-dashboard
    action: wait
    until:
      url: { contains: /dashboard }
      selector: "#stats"
    timeout: 15
  - id: open-menu
    action: click
    retries: 2
    target: { role: button, name: Menu }
```

The engine records only text length for `type` steps (never the typed value), captures a failure screenshot
when an artifact sink is configured, still runs `teardown` after failures/timeouts, and treats optional-step
failures as non-fatal.

An `ai` step is driven by the desktop agent, so the engine cannot see which element it used. Before the step the
browser adapter installs a passive page listener (through the read-only CDP channel) and registers it for every
document the page loads from then on: a site that reloads or navigates mid-step takes its listeners with the old
document, and the step would otherwise report that the page received nothing. After the step the report's
`result.ai.actions` lists what the page received: clicks with a stable selector, role and name, typing with only
the length of the field's value, and non-printing keys such as Enter or Tab. When the step passed and the page
received exactly one click, `result.ai.learned` holds that click as `{target: {selector, fallback}}`. When the step
recorded nothing, `result.ai.recorder` says what the page could answer — whether the CDP channel was there, whether
its listener was in the current document, and how many records the page held — so an empty list is not read as
"the agent did nothing".

The desktop report lists these as **Learned from this run** with a **Keep as click target** button, which writes
the target into the step as a `learned` block (the step editor can forget it again):

```yaml
  - id: open-sign-in
    action: ai
    instruction: Open the sign in form
    learned:
      target: { selector: "#login", fallback: [{ role: link, name: Login }] }
```

On the next run the engine tries the learned target first, with its fallbacks, and does not ask the model when it
is found (`result.ai.replayed: true`). When the page no longer has it, the model-driven path runs as before and the
report says why the replay was skipped (`replay_error`). The instruction's safety check applies to the replay too,
so a learned target never bypasses the risky-action policy.

When a deterministic step (`click`, `type`, `select`, …) cannot find its target, the engine asks the model once,
after the last retry: it lists the page's interactive elements (selector, role and name, through the same CDP
channel) and asks which one the step most likely meant. The answer goes into the report as `result.heal`
(`looked_for`, `suggested`, `reason`) and is **never executed during the run**; the step has failed and stays
failed. The desktop report shows it with a **Use suggested target** button that writes the suggestion into the
step. Only a selector from the page's own element list is accepted, so the model cannot invent one. This costs one
model call per failed step with a missing target.

**Record model I/O in the report** (off by default) keeps, for every step, what each model call was asked and what it
answered (`result.model`: `purpose` `act`/`judge`/`suggest`/`decide`, the prompt text without images, truncated to
2000 characters, the response truncated to 500, and the model name). The desktop report lists them under **Model I/O**,
one collapsible entry per call. Use it to tune prompts and estimate cost; the prompts contain page text, so turn it
off before uploading reports from pages with sensitive data. A page that shows a password field is left out even with
the switch on: the call still runs and still counts, only its prompt and answer are not written down, because a
sign-in page is the text least wanted in a report that may be uploaded.

**Element coverage** is always on: after every step the browser adapter lists the page's interactive elements
(selector, role and accessible name, through the read-only CDP channel), and the report's `element_coverage` lists
per page how many controls were shown, how many were operated (a deterministic step's target, a learned replay, or a
click or typing the page recorder saw during an `ai` step) and which ones nobody touched, up to 50 per page. Pages
that differ only by query string count as one page. The desktop report shows them under **Coverage**, one collapsible
entry per page. A control that was only seen is a flow the run never exercised; the list does not judge whether that
flow matters.

## Free exploration

`Charter` contains `name`, `goal`, `startUrl`, `allowedOrigins` (defaults to the start URL's origin) and a
`Budget` (`maxSeconds`, `maxSteps`, `maxModelCalls`, `maxCostUsd`). The `Explorer`:

- refuses to start outside the allowed origin;
- asks a `Brain` for the next decision (`act`, `finding` or `finish`);
- runs `act` through the `AiActor` and observes again;
- stops if the browser navigates outside the allowed origin and records a safety finding;
- records new console errors, failed network requests and AI findings as `suspected` findings with screenshots;
- tracks visited URLs as coverage and enforces all budgets;
- notices when the brain repeats itself: the same instruction that leaves the URL and visible text unchanged twice
  in a row gets a note in the next prompt to change course, and the third time ends the run (`stop_reason: loop`,
  `explore_loop` event) instead of spending the remaining budget.

Page text is passed to the brain as observation data, not instructions. Safety checks belong in the bridge
and adapter; an exploratory agent cannot bypass them by reading page content.

By default the brain and the `aiVisual` judge work from page text only. With **Send page screenshots to the
model** enabled in the session settings (`sendScreenshots`), the brain also receives the screenshot, and
`aiVisual` checks are judged from the screenshot by the same OpenAI-compatible model; each `aiVisual`
assertion in the report says whether it was judged from the `screenshot` or from `text only`.

## Report and backend

Run reports contain the fields accepted by `PUT /api/v1/runs/{run_id}`: `mode` (`cases`/`explore`/`mixed`),
`status`, `target`, `started_at`/`ended_at`, `usage`, `coverage` (pages visited), `element_coverage` (controls
shown and operated per page; the backend stores it and returns it in the run detail), `cases`, `steps` (with nested `assertions`),
`findings` and `artifacts`. See [backend/README.md](../backend/README.md) for the API, environment variables
and Docker Compose setup (PostgreSQL + MinIO). Upload is idempotent: artifacts are PUT by id with metadata
headers, then the full report is PUT. The local queue (`ReportQueue`) keeps reports and artifacts until
uploaded and lets the desktop retry offline. Every attempt leaves a report, including one whose browser window never
came up: it is stored as `failed` with no steps, so a run that could not start is visible in the report list instead
of vanishing with only a message in the window.

## Safety and privacy

- Configured cases and exploration share a testing safety policy (`bridge/openskydive_bridge/testing/safety.py`):
  every navigation and post-step URL must stay inside the allowed origins (from the session's allowed-origin list,
  or the session/case base URLs when no explicit list is set). An origin is matched whole — scheme, host and port —
  so `http://127.0.0.1:8080` and `https://127.0.0.1:8080` are different entries and a bare `127.0.0.1:8080` names
  nothing: the session says so and refuses to run rather than dropping the line and then refusing every page. Steps whose title, instruction, target or value
  look risky (send, delete, pay, submit, password, etc.) are refused unless **Allow risky actions** is enabled;
  explore decisions are checked the same way. `gate.py` stays in force for AI agent tool calls.
- Reports, queued files and live progress events are scrubbed with `redact.py` (model keys, the backend token and
  secret-looking case variables) before they are stored or uploaded. Screenshots are binary artifacts and cannot be
  scrubbed; use test data and keep the origin list tight. Screenshots are sent to the model only when **Send page
  screenshots to the model** is on.
- The model also receives page text for `ai` steps, exploration and `aiVisual` checks, and, when a step's target is
  missing, the page's interactive elements (selector, role and accessible name) to pick a suggested replacement.
  Typed values are never sent or recorded, only their length.
- With **Record model I/O in the report** on, the prompts sent to the model (which include page text and element
  names) and the model's answers are written into the local report and are uploaded with it when upload is on.
  A page that shows a password field is never recorded this way, even with the switch on.
- Every run lists, per page, the interactive elements the page showed (selector, role and accessible name) in the
  local report's `element_coverage`, uploaded with the rest of the report. Typed values are not included.
- Only one testing session runs at a time; Stop terminates the runner process tree and its browser (Job Object on
  Windows, process group on Unix).
- openSkydive's existing safety modules (`gate.py`, `arbiter.py`, `hands_off.py`, `scope.py`, `redact.py`, and
  `plan_steps.py` for the password-field check) remain in force for real tasks and must stay in force for the
  production testing adapter.
- The backend is an optional, user-configured network destination. Uploaded screenshots/logs can contain
  test data; upload can be disabled or limited to metadata. See [Privacy](privacy.md).

## Development

```bash
# Backend unit tests (SQLite + local artifact store)
uv venv backend/.venv
uv pip install --python backend/.venv/Scripts/python.exe -e "backend[dev]"
backend/.venv/Scripts/python.exe -m pytest -q backend/tests

# Testing package tests (uses any Python with pytest, httpx, PyYAML, and bridge on PYTHONPATH)
PYTHONPATH=bridge backend/.venv/Scripts/python.exe -m pytest -q \
  bridge/tests/test_testing_cases.py bridge/tests/test_testing_explore.py \
  bridge/tests/test_testing_report.py bridge/tests/test_testing_cli.py

# The desktop's testing commands against the real bridge: the same command line, request file and answer.
# No browser, no model and no key. CI runs it in the `core` and `core-windows` jobs.
OPENSKYDIVE_TEST_PYTHON=bridge/.venv/bin/python cargo test --manifest-path src-tauri/Cargo.toml \
  --test testing_bridge -- --ignored

# The built app opens the testing window on a test X server and paints it (CI: the ui-linux-smoke job).
# `--open-testing` exists for this trial alone: a trial has no tray menu to click and no webview to ask.
PYTHONPATH=qa bridge/.venv/bin/python -m pytest -q qa/linux-smoke/test_testing_window.py
xvfb-run -a -s "-screen 0 1920x1080x24" dbus-run-session -- sh -c \
  'openbox & PYTHONPATH=qa bridge/.venv/bin/python qa/linux-smoke/testing_window.py \
     --app src-tauri/target/debug/openskydive --out /tmp/testing-window'

# Desktop view tests
npx tsc --noEmit && npx vitest run tests/testing.test.ts

# The guide's pictures, from the built frontend and a report of a real run (fixtures in scripts/demo-testing/)
npm run build && uv run scripts/demo-testing/capture.py

# The real browser adapter, against a real Chrome and a page from 127.0.0.1. No model, no key, no network.
# The CDP checks need only Chrome; the rest also need the built computer-use driver (scripts/setup-agent.ps1)
# and skip with a reason without it. Not in CI: it opens a real window and sends real input.
OPENSKYDIVE_LIVE=1 bridge/.venv/Scripts/python.exe -m pytest -q -s tests/live_testing.py

# Three more of those checks drive a real model: the desktop agent for an `ai` step, the exploration brain's
# observe-decide-act loop, and a repair suggestion for a target that is gone. They need the model environment
# (OPENSKYDIVE_PROVIDER, OPENSKYDIVE_API_BASE, OPENSKYDIVE_MODEL and its key) and ask for them separately,
# because they cost calls and move the real mouse and keyboard.
OPENSKYDIVE_LIVE=1 OPENSKYDIVE_LIVE_MODEL=1 bridge/.venv/Scripts/python.exe -m pytest -q -s tests/live_testing.py
```
