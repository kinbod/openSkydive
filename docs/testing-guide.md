[← openSkydive](../README.md) · [All guides](README.md)

# AI Web testing: the guide

This guide is about **using** it: opening the window, writing a case, running a session, reading the report,
and driving it from the command line. For **what is implemented and how far it has been verified**, see the
development document [AI Web testing](testing.md).

## 1. What it does

It tests web pages on top of openSkydive's real desktop agent, in two modes that share one browser, one set of
safety checks and one report format:

- **Configured cases**: cases you write in YAML or with the form. Steps are either deterministic actions (open,
  click, type, press, assert, …) or `ai` steps — one sentence handed to the desktop agent to carry out.
- **Free exploration**: you give a goal (a "charter") and the model looks at the page, decides what to do next and
  does it, while the run records coverage, console and network errors, and the model's own findings, with
  screenshots as evidence.

Every action is **real input**: it opens a dedicated Chrome/Edge window and sends real clicks and keys, rather than
pushing events into the DOM. That finds what only a click finds — and it means you must not touch the mouse or
keyboard while a session runs.

## 2. Before you start

1. **Build the input driver**: `scripts/setup-agent.ps1` on Windows, `scripts/setup-agent.sh` on macOS and Linux.
   Without it a session fails before a browser opens and still leaves a `failed` report, rather than vanishing.
2. **Configure a model.** A testing session uses the model you set in openSkydive's settings (provider, API base,
   model name, key). Cases with no `ai` step, no `aiVisual` check and no exploration need no model at all.
3. **Have something to test.** A local server, or an address you are allowed to test. Note its origin, such as
   `http://127.0.0.1:3000` — an origin includes its scheme and port, so `http` and `https` are different entries.

## 3. Your first run

1. Tray menu → **Testing…**. The window is titled "openSkydive Testing". While developing you can also start the
   app with `--open-testing`.
2. Click **New case** and fill in **Case name** and **Base URL** (say `http://127.0.0.1:3000`).
3. Add three steps: `goto` `/`; a `click` whose locator is **Text**; an `assert` with one **visibleText** check
   holding words the page should show.
4. In **Test session**, set **Run mode** to **Configured cases**. Leave **Allowed origins** empty — with nothing
   written, the case's base URL is used.
5. Press **Start test session**. A dedicated browser window opens; **do not move the mouse or type** while it runs.
   The log in the window shows each step as it happens.
6. Read the result under **Report / findings**: every step, every assertion, a screenshot for each failure, and
   per-page control coverage.

## 4. The four parts of the window

The window is a workbench. Wide enough (1240px or more) it is three columns that each scroll on their own — the
case list at the left, the case you are editing in the middle, and at the right the session above its report — with
**Start** and **Stop** kept at the bottom of the session panel. Narrower, the four parts fall into one column the
page scrolls.

| Part | What is in it |
| --- | --- |
| Case list | **New case**, **Import YAML**, **Export YAML**, **Save project**. Cases are stored locally; the YAML belongs in version control. |
| Case editor | **Form** and **YAML** tabs, switchable at any time; **Apply YAML** reports which step is invalid. Steps are added, removed and reordered. |
| Test session | Mode, charter, allowed origins, four budgets, backend URL and project token, three switches. See 4.2. |
| Report / findings | The live log (last 200 lines), per-step results and assertions, **Coverage**, **Model I/O**, **Learned from this run**, and a repair **suggested target**. Also **Load report JSON** to reopen an older report. |

The window speaks the app's language, English or Simplified Chinese.

### 4.1 What a case holds

**Case name**, **Case ID** (letters, digits, `.` `_` `-`), **Base URL**, **Tags**, **Priority** (P0–P3),
**Description**, **Variables**, and three groups of steps: **Setup**, **Steps**, **Teardown**.

![用例编辑器](../assets/testing/case-editor.png)

*The editor of one case: its steps, each with an action, a title and its own fields; the `assert` step lists
its checks with the expected value as it is stored.*

Variables are written `{{name}}` and substituted in any string of a step. **Teardown runs even after
a failure or a timeout.**

### 4.2 Test session settings

| Setting | Default | What it does |
| --- | --- | --- |
| Run mode | Cases, then exploration | Configured cases / free exploration / both |
| Exploration charter | Explore the most important user flows and look for bugs | Only used in exploration |
| Allowed origins (one per line) | empty = the session's and cases' base URLs | One per line, scheme and port included |
| Time budget (s) | 300 | Longest an exploration may run |
| Step budget | 40 | How many actions an exploration may take |
| Model-call budget | 80 | How many model calls one session may make |
| Cost budget (USD) | 1 | Estimated spend ceiling |
| Backend URL | `http://127.0.0.1:8080` | Where reports go, see section 8 |
| Project token | empty | Once typed it is kept in the system keychain and reused when the field is blank |
| Upload results to backend | on | Off keeps every report on this machine |
| Allow risky actions | off | Needed for steps that mention send, delete, pay, submit or password |
| Send page screenshots to the model | off | Exploration and `aiVisual` then judge from the picture; costs more tokens |
| Record model I/O in the report | off | Writes each call's prompt and answer into the report; never on a page showing a password field |

The four budgets bound **exploration** only. Configured cases are bounded by the case's `timeout` and each step's
`retries`.

![The session panel](../assets/testing/session.png)

*Run mode, the exploration charter, allowed origins — note the format the field's own placeholder shows — the four
budgets, the backend address and token, and the three switches.*

## 5. Writing a case

```yaml
version: 1
id: login-flow
name: Login flow
baseUrl: http://127.0.0.1:3000
tags: [smoke]
priority: P1
variables:
  user: tester
timeout: 120           # the whole case, in seconds
onFailure: stop        # stop | continue
setup: []
steps:
  - id: open
    action: goto
    url: /
  - id: wait-form
    action: wait
    until:
      selector: "#login"
      text: Sign in
    timeout: 15
  - id: login
    action: click
    retries: 2
    target:
      text: Login
      fallback:
        - role: link
          name: Login
        - selector: "#login"
  - id: type-user
    action: type
    target: { selector: "#q" }
    text: "{{user}}"
  - id: check
    action: assert
    checks:
      - url: { contains: /login }
      - visibleText: Sign in
      - elementVisible: { role: button, name: Sign in }
      - aiVisual: "the sign in button is green"
teardown: []
```

### 5.1 Actions

| Action | Required | Optional | Notes |
| --- | --- | --- | --- |
| `goto` | `url` | — | Relative paths resolve against `baseUrl` |
| `wait` | `seconds` or `until` (one, not both) | `timeout` (default 10 s) | `until` polls every 250 ms until `url`, `text` and `selector` all hold |
| `refresh` | — | — | Reloads the page |
| `click` | `target` | — | A real click |
| `type` | `target`, `text` | — | Real typing; the report records only the length |
| `press` | `key` | — | The driver's key names: `Enter`, `Tab`, `Escape`, `Backspace`, the arrows `left` / `right` / `up` / `down`, chords such as `ctrl+s` |
| `scroll` | — | `direction` (default `down`), `amount` (default 500) | Scrolls the page |
| `select` | `target`, `value` | — | Picks a dropdown option |
| `upload` | `target`, `path` | — | The `target` must be a `selector` locator, otherwise the native file picker raises a clear error |
| `download` | `target` | `saveAs` | The file appears in the test profile's `Downloads` folder |
| `ai` | `instruction` | `learned` | Hands one instruction to the desktop agent, see 5.4 |
| `assert` | `checks` (at least one) | — | Checks belong on `assert` steps only |
| `fixture` | `name` | — | Calls a registered fixture, see 5.8 |

Any step may also set `id`, `title`, `timeout`, `optional: true` (its failure is not fatal) and `retries` (a failed
step runs again up to that many times; one that only passes on a later attempt is reported `flaky`).

### 5.2 Locators

A `target` names exactly one kind, and may carry a `fallback` list (tried in order, not nestable):

| Form | Notes |
| --- | --- |
| `{ text: Login, exact: true, nth: 0 }` | Visible words. Case-insensitive unless `exact: true`, because CSS can show "Score" as "SCORE" |
| `{ role: button, name: Sign in }` | Accessible role plus name |
| `{ selector: "#login" }` | CSS selector; the element's viewport coordinates come from a read-only CDP connection, then a real click |
| `{ visual: the red rounded button }` | The **local locate model** looks at the picture and answers a point — the same model, and the same confidence floor, as the agent's `locate` tool. That model is optional: where it cannot run, the step fails with the reason, so give it a `fallback` as well |
| `{ point: { x: 0.5, y: 0.8 } }` | Normalized coordinates, 0 to 1 |

### 5.3 Checks

`url`, `title` (a string, or one of `{equals|contains|regex}`), `visibleText` / `textVisible`, `elementVisible`
(a locator), `elementValue` (locator plus expected value), `aiVisual` (one sentence judged by the model).

`visibleText` looks for the words a person can see: it reads the accessibility tree first and, when the tree leaves
a word out (Chrome does not carry a bare `<label>`), the rendered page after. The report says which of the two found
it. Matching ignores case unless you write `exact: true`.

Quote numbers inside a check: `title: { contains: "2048" }`, not `title: { contains: 2048 }`. YAML reads the second
as a number and the case fails to load with `contains must be a string`.

Checks belong on `assert` steps only. A case with `checks` on any other step is rejected **when it loads**: such a
check would run after the step's action had already been sent, and a retry would send that action again. Put the
check in its own `assert` step after the action.

### 5.4 An `ai` step and what it learns

An `ai` step runs in the desktop agent, so the engine cannot see which element it used. Before the step the browser
adapter installs a passive page listener (over the read-only CDP channel) and registers it for every document the
page loads after that — a site that reloads or navigates mid-step takes its listeners away with the old document, and
the step would report that the page received nothing. Afterwards the report's
`result.ai.actions` lists what the page actually received: clicks with a stable selector, role and name, typing with
only the length, and non-printing keys such as Enter or Tab. When the step passed and the page received exactly one
click, that click is offered as `result.ai.learned`.

The desktop report lists these under **Learned from this run** with a **Keep as click target** button, which writes
the target into the case as a `learned` block:

```yaml
  - id: open-sign-in
    action: ai
    instruction: Open the sign in form
    learned:
      target: { selector: "#login", fallback: [{ role: link, name: Login }] }
```

The next run **tries that target first** and does not ask the model when it is found (`result.ai.replayed: true`);
only when the page no longer has it does the model-driven path run, and the report says why the replay was skipped.
The instruction's safety check applies to the replay too, so a learned target never bypasses the risky-action policy.
The step editor can **forget** it again.

### 5.5 When a target is gone

When a deterministic step (`click`, `type`, `select`, …) has used up its retries and still cannot find its target,
the engine asks the model once: it lists the page's interactive elements (selector, role and accessible name) and
asks which one the step most likely meant. The answer goes into the report as `result.heal` (`looked_for`,
`suggested`, `reason`) and is **never executed during the run** — the step has failed and stays failed.

Only **Use suggested target** in the report writes it into the step. A selector that is not in the page's own element
list is refused, so the model cannot invent one. Each such failed step costs one model call.

### 5.6 Variables

Values in `variables` replace `{{name}}` in **any string of a step** — its url, text, key, instruction and locator
values included. A placeholder with no matching variable stops the case with `unknown variable '<name>'`, rather than
sending the braces to the page. A value that looks like a key is scrubbed from reports and events, but **do not put a
real password in a case**: reports may be uploaded, and page text goes to the model.

### 5.7 Teardown

`teardown` runs after failures and timeouts too, which is what makes it the place to restore test data.

### 5.8 Fixtures

A `fixture` step needs a registry of name to action. **The desktop runner registers none**, so a `fixture` step
reports `unknown testing fixture`. To use one, pass it when constructing the browser in code:
`ComputerUseBrowser(..., fixtures={"reset_test_data": fn})`. The example in the development document keeps such a
step to show the shape, not because it works out of the box.

## 6. Free exploration

Exploration runs from a charter: `name`, `goal`, `startUrl`, `allowedOrigins` (defaults to the start URL's origin)
and a budget (`maxSeconds`, `maxSteps`, `maxModelCalls`, `maxCostUsd`). In the window that is the **Exploration
charter** field and the four budget fields.

The runner:

- refuses to start outside the allowed origins;
- asks the model for the next decision each step: `act`, `finding` or `finish`;
- stops and records a safety finding if the browser navigates outside the allowed origins;
- records new console errors, failed network requests and model findings as `suspected` findings with screenshots;
- tracks visited URLs as coverage and enforces every budget;
- notices when the model repeats itself: the same instruction that leaves the URL and the visible text unchanged
  twice in a row gets a note in the next prompt to change course, and the third time ends the run
  (`stop_reason: loop`) instead of spending the rest of the budget.

Page text reaches the model as observation data, not as instructions, so an exploratory agent cannot talk its way
past the safety checks by reading the page.

By default the model works from page text only. With **Send page screenshots to the model** on, exploration decisions
and `aiVisual` checks are judged from the screenshot, and each `aiVisual` assertion in the report says whether it was
judged from the `screenshot` or from `text only`.

## 7. The command line

For batches and your own scripts. It needs `bridge` on `PYTHONPATH` and the built input driver.

```bash
# 1) Check a case file only: no browser, no model
python -m openskydive_bridge.testing validate cases.yaml

# 2) Run one session
python -m openskydive_bridge.testing run --request request.json --queue ./testing-queue

# 3) Send reports the local queue still owes to the backend
python -m openskydive_bridge.testing upload --queue ./testing-queue --base-url http://127.0.0.1:8080
# one run only: --run <run_id>   ·   attempts: --retries 3
```

`request.json` is the same shape the desktop sends the runner:

```json
{
  "run_id": "optional, generated when absent",
  "name": "optional",
  "casesYaml": "version: 1\nid: login-flow\n...",
  "session": {
    "mode": "cases",
    "baseUrl": "http://127.0.0.1:3000",
    "browser": "chrome",
    "profile": "fresh",
    "allowedOrigins": "http://127.0.0.1:3000",
    "allowRisky": false,
    "sendScreenshots": false,
    "recordModelIo": false,
    "maxSeconds": 300,
    "maxSteps": 40,
    "maxModelCalls": 80,
    "maxCostUsd": 1
  }
}
```

- **Model environment**: `OPENSKYDIVE_PROVIDER=custom`, `OPENSKYDIVE_API_BASE`, `OPENSKYDIVE_MODEL`,
  `OPENSKYDIVE_API_KEY`. Keep the key in the environment — not in a command line, a request file or a commit.
- **Backend token**: `OPENSKYDIVE_BACKEND_TOKEN`, or the `token` field of `request.json` (it is taken out of the
  request and given only to the child process).
- **Output**: one JSON event per line on stdout as `{"event": {...}}`, then the result JSON last.
- **Exit code**: `0` only when `status == completed`. Failing cases, a browser that never opened and a session that
  raised all give `1`; an unreadable request file gives `2`. A script asking "did the cases pass?" reads this number.
- **Local queue**: `--queue` holds one folder per run — `<run_id>/report.json` and `<run_id>/artifacts/` for the
  screenshots and other evidence. The desktop's queue is `testing/queue/` inside its data directory
  (`OPENSKYDIVE_HOME` moves that directory while developing); requests waiting to run sit under its `requests/`.

Called as a library (`run_session(request, queue_root, ...)`), you can pass your own `browser_factory`. A browser
handed in already running is borrowed: the runner leaves it open.

## 8. Reports and the backend

Every attempt leaves a report, **including one whose browser window never came up**: it is stored as `failed` with no
steps, so a run that could not start is visible in the report list instead of vanishing with only a message in the
window.

A report carries `mode`, `status`, `target`, start and end times, `usage` (model calls and estimated cost),
`coverage` (pages visited), `element_coverage` (per page: controls shown, how many were operated, and which nobody
touched, up to 50 per page), `cases`, `steps` with nested `assertions`, `findings` and `artifacts`.

The backend is optional and yours to run:

```bash
cd backend && docker compose up --build          # listens on http://127.0.0.1:8080
docker compose exec backend openskydive-backend-manage create-project --id my-project
```

Upload is idempotent: artifacts are PUT by id first, then the whole report. A failed upload stays in the local queue
for the desktop to retry, so reports can be collected offline. Without a backend everything still works; reports just
stay on this machine. See [backend/README.md](../backend/README.md).

![The report and its control coverage](../assets/testing/report.png)

*The report of a real run against a live site: the outcome, model calls and cost, findings, and the coverage entry
opened -- this page showed 26 controls, one of them operated, and lists the rest by selector.*

**Reading coverage**: a control that was only seen is a flow this run never exercised. The list does not judge
whether that flow matters — that part is yours.

## 9. Safety and privacy

- **Origins match whole**: scheme, host and port. `http://127.0.0.1:8080` and `https://127.0.0.1:8080` are different
  entries, and a bare `127.0.0.1:8080` names nothing: the session says so and refuses to run rather than dropping the
  line and then refusing every page. A navigation outside the allowed origins fails the step and stops later steps.
- **Risky actions are refused by default**: a step whose title, instruction, target or value mentions send, delete,
  pay, submit or password does not run unless you turn on **Allow risky actions**. Exploration decisions are checked
  the same way, and `gate.py` still governs the AI step's tool calls.
- **What you type is not recorded**: `type` steps keep only the length. Case variables that look like keys, the
  backend token and model keys are scrubbed from reports, queued files and live events by `redact.py`.
- **Screenshots** go to the model only with **Send page screenshots to the model** on. They are binary evidence and
  cannot be scrubbed: use test data and keep the origin list tight.
- **Model I/O recording** writes the prompts (which include page text and element names) and the answers into the
  local report, and uploads them when upload is on. **A page that shows a password field is never recorded**, even
  with the switch on.
- **One session at a time.** **Stop test session** ends the runner process tree and the browser it opened (Job
  Object on Windows, process group on Unix).
- openSkydive's own safety modules (`gate.py`, `arbiter.py`, `hands_off.py`, `scope.py`, `redact.py`) stay in force
  inside a testing session.

## 10. Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| The page says "can't reach this page / localhost refused" | A server bound to IPv4 only is reached through `localhost`, which resolves to `::1` first: write `http://127.0.0.1:8080` in the case. And `http://localhost:8080` is a different origin from `http://127.0.0.1:8080`, so the base URL and the allowed origins must say it the same way |
| `failed` at once, no steps in the report | The input driver is not built (`scripts/setup-agent.ps1` / `setup-agent.sh`), or the browser window never came up |
| The window says "The testing runner is not connected in this build" | No bridge runner sits next to this build. An installed build ships one; from a source checkout run `scripts/setup-agent.ps1` or `setup-agent.sh` first. Cases still save locally and export as YAML |
| `allowed origins need a scheme` | One origin line has no scheme; write `http://host:port` |
| A step shows Refused | It matched a risky word. Turn on **Allow risky actions** once you are sure, or reword the step |
| A `visual` step fails | No local locate model can run on this machine: it wants a GPU (or `OPENSKYDIVE_LOCATE_DEVICE=cpu`) plus the weights. The report says why; give the step a `fallback` (`selector` / `role` / `text`), or set the model up per [the local model](local-model.md) |
| An `upload` step errors | Its `target` must use a `selector` locator, so the file goes in over read-only CDP |
| `unknown testing fixture` | The desktop runner registers no fixtures, see 5.8 |
| The `ai` step or exploration does nothing | No model configured, or the key is not accepted; check openSkydive's settings |
| Clicks land somewhere else | The runner scales page coordinates into device pixels for scaled displays; if a point is still wrong, prefer `selector` or `role` over `point` |
| The case failed although every step shows passed | Check the case timeout: it defaults to 120 s, and one `ai` step on a real site measured 63 s and 103 s here. Raise `timeout` to 300-420 for cases that ask the agent to work |
| An `ai` step reports the page received nothing | Read `result.ai.recorder` in the report: `cdp: false` means there is no read-only CDP connection, `listener: false` means the page changed document and the listener is not in the new one, and a `live` or `stored` count with no actions means the read-back itself failed |
| Target not found | Read **suggested** in the report and press **Use suggested target**; or add `retries` and a `fallback` |
| The words are on the page but the check says no | `visibleText` already falls back to rendered text; if it still fails, use `elementVisible` with a `selector` |
| Want it in CI | Do not: it opens a real window and sends real input. CI runs the unit tests and the cross-process contract test |
| A step reports `flaky: true` | It only passed on a retry. Check whether the wait before it is too short, or whether the page is genuinely unstable |
