import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { beforeEach, describe, expect, it } from "vitest";
import {
  CaseFormatError,
  defaultLocator,
  defaultSession,
  newTestCase,
  parseCaseYaml,
  parseCasesYaml,
  serializeCaseYaml,
  serializeCasesYaml,
  substituteVariables,
  validateCaseText,
  type TestCase,
} from "../src/testing/caseModel";
import {
  CASES_KEY,
  SESSION_KEY,
  createTestingView,
  describeTestingEvent,
  loadProject,
  loadSession,
  saveProject,
  saveSession,
  type TestingRunRequest,
} from "../src/testing/testingView";
import { testingText } from "../src/testing/testingText";

const SAMPLE = `
version: 1
id: login-flow
name: Login flow
description: Signs in
tags: [smoke, auth]
priority: P1
baseUrl: https://app.test/
variables:
  user: tester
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
  - id: point
    action: click
    target:
      point: {x: 0.5, y: 0.25}
  - id: check
    action: assert
    checks:
      - url: https://app.test/login
      - visibleText: Sign in
      - elementVisible:
          role: button
          name: Sign in
      - elementValue:
          target:
            selector: "#q"
          value: tester
      - aiVisual: "the button is green"
`;

function memoryStorage(): Storage {
  const data = new Map<string, string>();
  return {
    get length() {
      return data.size;
    },
    clear: () => data.clear(),
    getItem: (key) => data.get(key) ?? null,
    key: (index) => [...data.keys()][index] ?? null,
    removeItem: (key) => void data.delete(key),
    setItem: (key, value) => void data.set(key, value),
  };
}

describe("testing YAML case model", () => {
  it("parses every locator and check type and round-trips", () => {
    const parsed = parseCaseYaml(SAMPLE);
    expect(parsed.id).toBe("login-flow");
    expect(parsed.priority).toBe("P1");
    expect(parsed.tags).toEqual(["smoke", "auth"]);
    const click = parsed.steps[1]!;
    expect(click.target?.kind).toBe("text");
    expect(click.target?.fallback.map((item) => item.kind)).toEqual(["role", "selector"]);
    expect(click.target?.fallback[0]?.name).toBe("Login");
    const point = parsed.steps[4]!.target!;
    expect([point.kind, point.x, point.y]).toEqual(["point", 0.5, 0.25]);
    expect(parsed.steps[5]!.checks.map((check) => check.kind)).toEqual(["url", "visibleText", "elementVisible", "elementValue", "aiVisual"]);
    expect(parseCaseYaml(serializeCaseYaml(parsed))).toEqual(parsed);
  });

  it("keeps a wait condition and step retries through a YAML round-trip", () => {
    const parsed = parseCaseYaml(
      [
        "id: waits",
        "name: Waits",
        "steps:",
        "  - id: w",
        "    action: wait",
        "    until:",
        "      url: {contains: /dash}",
        "      text: Ready",
        "      selector: '#stats'",
        "    timeout: 5",
        "  - id: c",
        "    action: click",
        "    retries: 2",
        "    target: {text: Login}",
      ].join("\n"),
    );
    expect(parsed.steps[0]!.until).toEqual({ url: { contains: "/dash" }, text: "Ready", selector: "#stats" });
    expect(parsed.steps[0]!.seconds).toBeUndefined();
    expect(parsed.steps[1]!.retries).toBe(2);
    const yaml = serializeCaseYaml(parsed);
    expect(yaml).toContain("until:");
    expect(yaml).toContain("retries: 2");
    expect(parseCaseYaml(yaml)).toEqual(parsed);
    for (const [source, message] of [
      ["id: x\nname: X\nsteps:\n  - id: w\n    action: wait\n    until: {bogus: 1}\n", "until"],
      ["id: x\nname: X\nsteps:\n  - id: w\n    action: wait\n    until: ready\n", "until"],
      ["id: x\nname: X\nsteps:\n  - id: w\n    action: wait\n    seconds: 1\n    until: {text: Ready}\n", "until"],
      ["id: x\nname: X\nsteps:\n  - id: a\n    action: goto\n    url: /\n    retries: -1\n", "retries"],
      ["id: x\nname: X\nsteps:\n  - id: a\n    action: goto\n    url: /\n    retries: many\n", "retries"],
    ] as const) {
      expect(() => parseCaseYaml(source), message).toThrow(new RegExp(message));
    }
  });

  it("parses multi-case documents and lists", () => {
    const caseA = newTestCase("a");
    const caseB = newTestCase("b");
    expect(parseCasesYaml(serializeCasesYaml([caseA, caseB])).map((item) => item.id)).toEqual(["a", "b"]);
    const listed = serializeCaseYaml(caseA).replace(/^id: a$/m, "id: c");
    expect(parseCasesYaml(listed)[0]!.id).toBe("c");
  });

  it("rejects invalid cases with a path", () => {
    for (const [source, message] of [
      ["id: x\nname: X\nsteps: []\n", "at least one step"],
      ["id: x\nname: X\nsteps:\n  - action: jump\n", "unknown action"],
      ["id: x\nname: X\nsteps:\n  - action: click\n", "click needs target"],
      ["id: x\nname: X\nsteps:\n  - id: a\n    action: refresh\n  - id: a\n    action: refresh\n", "duplicate step"],
      ["id: x\nname: X\nsteps:\n  - action: click\n    target:\n      point: {x: 2, y: 0.1}\n", "x must be between"],
      ["id: x\nname: X\nsteps:\n  - action: assert\n    checks:\n      - mystery: yep\n", "unknown check"],
      ["id: x\nname: X\nsteps:\n  - action: click\n    target:\n      text: a\n      role: button\n", "exactly one locator"],
    ] as const) {
      expect(() => parseCasesYaml(source), message).toThrow(CaseFormatError);
      expect(validateCaseText(source).length, message).toBeGreaterThan(0);
      expect(() => parseCasesYaml(source)).toThrow(new RegExp(message));
    }
  });

  it("substitutes variables without dropping unknown ones", () => {
    expect(substituteVariables("Sign in as {{user}}", { user: "ada" })).toBe("Sign in as ada");
    expect(substituteVariables({ text: "{{missing}}" }, {})).toEqual({ text: "{{missing}}" });
    expect(defaultLocator("point")).toMatchObject({ kind: "point", x: 0.5, y: 0.5, fallback: [] });
  });
});

describe("testing desktop view", () => {
  let root: HTMLElement;
  let storage: Storage;

  beforeEach(() => {
    document.body.replaceChildren();
    root = document.createElement("main");
    document.body.append(root);
    storage = memoryStorage();
  });

  it("loads, saves and recovers the local project", () => {
    expect(loadProject(storage).map((item) => item.id)).toEqual(["first-case"]);
    const custom: TestCase = { ...newTestCase("saved"), name: "Saved case" };
    saveProject([custom], storage);
    expect(loadProject(storage)[0]!.name).toBe("Saved case");
    storage.setItem(CASES_KEY, "not: [valid");
    expect(loadProject(storage)[0]!.id).toBe("recovered-case");

    const session = { ...defaultSession(), mode: "explore" as const, backendUrl: "https://backend.test" };
    saveSession(session, storage);
    expect(loadSession(storage)).toEqual(session);
    storage.setItem(SESSION_KEY, "{broken");
    expect(loadSession(storage).mode).toBe("mixed");
  });

  it("edits cases in the form and syncs the YAML editor", async () => {
    const deps = { storage, text: testingText("en") };
    saveProject([parseCaseYaml(SAMPLE)], storage);
    createTestingView(root, deps);
    expect(root.textContent).toContain("openSkydive Testing");
    expect(root.querySelectorAll("[data-case]")).toHaveLength(1);

    const nameInput = [...root.querySelectorAll("input")].find((input) => input.value === "Login flow") as HTMLInputElement;
    expect(nameInput).toBeDefined();
    nameInput.value = "Renamed flow";
    nameInput.dispatchEvent(new Event("input"));
    expect(loadProject(storage)[0]!.name).toBe("Renamed flow");

    // Switch to YAML and check the form change is reflected.
    const yamlTab = [...root.querySelectorAll("button")].find((button) => button.textContent === "YAML")!;
    yamlTab.click();
    const textarea = root.querySelector("textarea.testing-yaml") as HTMLTextAreaElement;
    expect(textarea.value).toContain("name: Renamed flow");

    // Invalid YAML is reported and not applied.
    textarea.value = "id: z\nname: Z\nsteps:\n  - action: jump\n";
    textarea.dispatchEvent(new Event("input"));
    const apply = [...root.querySelectorAll("button")].find((button) => button.textContent === "Apply YAML")!;
    apply.click();
    expect(root.textContent).toContain("Invalid case");
    expect(loadProject(storage)[0]!.id).toBe("login-flow");

    // Valid YAML replaces the case.
    textarea.value = serializedWithId("changed");
    textarea.dispatchEvent(new Event("input"));
    apply.click();
    expect(loadProject(storage)[0]!.id).toBe("changed");
  });

  it("changes locator kinds on a step and adds/removes steps and checks", () => {
    saveProject([newTestCase("edit")], storage);
    createTestingView(root, { storage, text: testingText("en") });
    let selects = [...root.querySelectorAll("select")];
    const actionSelect = selects.find((node) => [...node.options].some((option) => option.value === "click")) as HTMLSelectElement;
    actionSelect.value = "click";
    actionSelect.dispatchEvent(new Event("change"));
    const locatorSelect = [...root.querySelectorAll("select")].find((node) => [...node.options].some((option) => option.value === "visual")) as HTMLSelectElement;
    locatorSelect.value = "visual";
    locatorSelect.dispatchEvent(new Event("change"));
    const visualInput = [...root.querySelectorAll("input")].find((node) => node.placeholder === "Visual description") as HTMLInputElement;
    // The locator input has no placeholder; find the field after "Visual description".
    const labels = [...root.querySelectorAll("label.testing-field")];
    const visualField = labels.find((label) => label.firstElementChild?.textContent === "Visual description");
    expect(visualField).toBeDefined();
    // A visual target goes to the optional local model, and the editor says so instead of letting the step fail silently.
    expect(root.textContent).toContain("local locate model");
    expect(root.textContent).toContain("optional");
    const input = visualField!.querySelector("input") as HTMLInputElement;
    input.value = "blue submit button";
    input.dispatchEvent(new Event("input"));
    expect(serializeCaseYaml(loadProject(storage)[0]!)).toContain("visual: blue submit button");

    // Add a step and set point locator (the new step is valid once it has a point).
    const addStep = [...root.querySelectorAll("button")].find((button) => button.textContent === "Add step")!;
    addStep.click();
    const pointKinds = [...root.querySelectorAll("select")].filter((node) => [...node.options].some((option) => option.value === "point"));
    pointKinds[pointKinds.length - 1]!.value = "point";
    pointKinds[pointKinds.length - 1]!.dispatchEvent(new Event("change"));
    expect(root.textContent).toContain("Point (x, y in 0..1)");
    expect(loadProject(storage)[0]!.steps).toHaveLength(2);

    // Assertion checks editor.
    const actionSelects = [...root.querySelectorAll("select")].filter((node) => [...node.options].some((option) => option.value === "assert"));
    actionSelects[actionSelects.length - 1]!.value = "assert";
    actionSelects[actionSelects.length - 1]!.dispatchEvent(new Event("change"));
    expect(root.textContent).toContain("Checks");
    const expectedInputs = () => [...root.querySelectorAll("label.testing-field")].filter((label) => label.firstElementChild?.textContent === "Expected value").map((label) => label.querySelector("input") as HTMLInputElement);
    expectedInputs()[0]!.value = "Welcome";
    expectedInputs()[0]!.dispatchEvent(new Event("input"));
    const addCheck = [...root.querySelectorAll("button")].find((button) => button.textContent === "Add check")!;
    addCheck.click();
    const afterAdd = expectedInputs();
    afterAdd[afterAdd.length - 1]!.value = "Home";
    afterAdd[afterAdd.length - 1]!.dispatchEvent(new Event("input"));
    expect(loadProject(storage)[0]!.steps[1]!.checks).toHaveLength(2);
  });

  it("passes the edited cases and session to the runner and shows runner errors", async () => {
    saveProject([parseCaseYaml(SAMPLE)], storage);
    let received: TestingRunRequest | null = null;
    createTestingView(root, {
      storage,
      text: testingText("en"),
      run: async (request) => {
        received = request;
      },
    });
    const goal = [...root.querySelectorAll("textarea")].find((area) => area.value.includes("Explore")) as HTMLTextAreaElement;
    goal.value = "Find form validation bugs";
    goal.dispatchEvent(new Event("input"));
    const start = [...root.querySelectorAll("button")].find((button) => button.textContent === "Start test session")!;
    start.click();
    await Promise.resolve();
    expect(received).not.toBeNull();
    expect(received!.session.goal).toBe("Find form validation bugs");
    expect(received!.session.allowRisky).toBe(false);
    expect(received!.casesYaml).toContain("id: login-flow");
    expect(received!.cases[0]!.id).toBe("login-flow");
    expect(root.textContent).toContain("Session requested");

    document.body.replaceChildren();
    const failingRoot = document.createElement("main");
    document.body.append(failingRoot);
    createTestingView(failingRoot, {
      storage,
      text: testingText("en"),
      run: async () => {
        throw new Error("runner unavailable");
      },
    });
    const failingStart = [...failingRoot.querySelectorAll("button")].find((button) => button.textContent === "Start test session")!;
    failingStart.click();
    await Promise.resolve();
    await Promise.resolve();
    expect(failingRoot.textContent).toContain("Could not start: runner unavailable");

    document.body.replaceChildren();
    const localRoot = document.createElement("main");
    document.body.append(localRoot);
    createTestingView(localRoot, { storage, text: testingText("en") });
    const localStart = [...localRoot.querySelectorAll("button")].find((button) => button.textContent === "Start test session")!;
    localStart.click();
    expect(localRoot.textContent).toContain("testing runner is not connected");
  });

  it("shows live runner events in the session log and status line", () => {
    saveProject([newTestCase("live")], storage);
    let handler: ((event: Record<string, unknown>) => void) | null = null;
    createTestingView(root, {
      storage,
      text: testingText("en"),
      subscribe: (callback) => {
        handler = callback;
      },
    });
    handler!({ type: "run_started", run_id: "r1", mode: "cases" });
    handler!({ type: "case_started", case: "live", name: "Live case" });
    handler!({ type: "step_started", step: "s1", title: "Click Login" });
    handler!({ type: "step_finished", step: "s1", status: "failed", error: "could not find target" });
    handler!({ type: "step_retry", step: "s1", attempt: 2, error: "could not find target" });
    handler!({ type: "step_finished", step: "s1", status: "passed" });
    handler!({ type: "assertion", kind: "visibleText", passed: false, message: "missing" });
    handler!({ type: "finding", severity: "high", title: "Broken badge" });
    handler!({ type: "explore_loop", instruction: "click the login button", repeats: 3 });
    handler!({ type: "run_finished", status: "completed", summary: "Done" });
    const log = root.querySelector(".testing-log")!;
    expect(log.textContent).toContain("Run started (cases)");
    expect(log.textContent).toContain("Case: Live case");
    expect(log.textContent).toContain("Step: Click Login");
    expect(log.textContent).toContain("retry #2: could not find target");
    expect(log.textContent).toContain("FAIL visibleText: missing");
    expect(log.textContent).toContain("Finding [high]: Broken badge");
    expect(log.textContent).toContain("Loop: click the login button ×3");
    expect(log.textContent).toContain("Run completed: Done");
    expect(root.querySelector(".testing-status")?.textContent).toBe("Click Login");
  });

  it("has a risky-actions switch and a stop button wired to its dependency", async () => {
    saveProject([newTestCase("ctrl")], storage);
    let stopped = 0;
    createTestingView(root, {
      storage,
      text: testingText("en"),
      stop: async () => {
        stopped += 1;
      },
    });
    const riskyLabel = [...root.querySelectorAll("label.testing-inline")].find((label) => label.textContent?.includes("Allow risky actions"))!;
    const risky = riskyLabel.querySelector("input") as HTMLInputElement;
    expect(risky.checked).toBe(false);
    risky.checked = true;
    risky.dispatchEvent(new Event("change"));
    expect(loadSession(storage).allowRisky).toBe(true);
    const stop = [...root.querySelectorAll("button")].find((button) => button.textContent === "Stop test session")!;
    stop.click();
    await Promise.resolve();
    expect(stopped).toBe(1);
    expect(root.textContent).toContain("Stopping…");
  });

  it("sends page screenshots to the model only when the switch is on", async () => {
    saveProject([newTestCase("shots")], storage);
    const captured: { request?: TestingRunRequest } = {};
    createTestingView(root, {
      storage,
      text: testingText("en"),
      run: async (request) => {
        captured.request = request;
      },
    });
    const label = [...root.querySelectorAll("label.testing-inline")].find((item) => item.textContent?.includes("Send page screenshots"))!;
    const toggle = label.querySelector("input") as HTMLInputElement;
    expect(toggle.checked).toBe(false);
    toggle.checked = true;
    toggle.dispatchEvent(new Event("change"));
    expect(loadSession(storage).sendScreenshots).toBe(true);
    const start = [...root.querySelectorAll("button")].find((button) => button.textContent === "Start test session")!;
    start.click();
    await Promise.resolve();
    expect(captured.request?.session.sendScreenshots).toBe(true);
  });

  it("keeps a learned target in the case YAML, and only on ai steps", () => {
    const parsed = parseCaseYaml(
      "id: ai-keep\nname: AI keep\nsteps:\n  - id: go\n    action: ai\n    instruction: Sign in\n    learned:\n      target: { selector: '#login', fallback: [{ role: link, name: Login }] }\n",
    );
    expect(parsed.steps[0]!.learned?.target.kind).toBe("selector");
    expect(parsed.steps[0]!.learned?.target.value).toBe("#login");
    expect(parsed.steps[0]!.learned?.target.fallback[0]?.name).toBe("Login");
    const yaml = serializeCaseYaml(parsed);
    expect(yaml).toContain("learned:");
    expect(yaml).toContain('selector: "#login"');
    expect(() =>
      parseCaseYaml("id: bad\nname: bad\nsteps:\n  - id: c\n    action: click\n    target: { text: Login }\n    learned: { target: { text: Login } }\n"),
    ).toThrow(CaseFormatError);
  });

  it("rejects checks on a step that acts, since they would run after the action was sent", () => {
    expect(() =>
      parseCaseYaml("id: x\nname: X\nsteps:\n  - id: c\n    action: click\n    target: { text: Login }\n    checks:\n      - visibleText: Welcome\n"),
    ).toThrow(/checks are only allowed on assert steps/);
    expect(() =>
      parseCaseYaml("id: x\nname: X\nsteps:\n  - id: a\n    action: assert\n    checks:\n      - visibleText: Welcome\n"),
    ).not.toThrow();
  });

  it("offers a learned target from the report and writes it into the case", async () => {
    saveProject([parseCaseYaml("id: ai-keep\nname: AI keep\nsteps:\n  - id: go\n    action: ai\n    instruction: Sign in\n")], storage);
    createTestingView(root, {
      storage,
      text: testingText("en"),
      run: async () => ({
        ok: true,
        report: {
          status: "passed",
          steps: [
            {
              case_key: "ai-keep",
              step_id: "ai-keep-go",
              action: "ai",
              title: "ai",
              status: "passed",
              result: { ai: { replayed: false, learned: { target: { selector: "#login", fallback: [{ role: "link", name: "Login" }] } } } },
            },
          ],
        },
      }),
    });
    const start = [...root.querySelectorAll("button")].find((button) => button.textContent === "Start test session")!;
    start.click();
    await Promise.resolve();
    await Promise.resolve();
    expect(root.textContent).toContain("AI keep › ai");
    const keep = [...root.querySelectorAll("button")].find((button) => button.textContent === "Keep as click target")!;
    keep.click();
    const kept = loadProject(storage)[0]!.steps[0]!.learned!;
    expect(kept.target.kind).toBe("selector");
    expect(kept.target.value).toBe("#login");
    expect([...root.querySelectorAll("button")].some((button) => button.textContent === "Keep as click target")).toBe(false);
  });

  it("lets a person forget a learned target in the step editor", () => {
    saveProject(
      [parseCaseYaml("id: ai-keep\nname: AI keep\nsteps:\n  - id: go\n    action: ai\n    instruction: Sign in\n    learned: { target: { selector: '#login' } }\n")],
      storage,
    );
    createTestingView(root, { storage, text: testingText("en") });
    expect(root.textContent).toContain("Replays: selector='#login'");
    const forget = [...root.querySelectorAll("button")].find((button) => button.textContent === "Forget learned target")!;
    forget.click();
    expect(loadProject(storage)[0]!.steps[0]!.learned).toBeUndefined();
  });

  it("offers a suggested target for a step whose target was missing and writes it into the step", async () => {
    saveProject([parseCaseYaml("id: heal\nname: Heal\nsteps:\n  - id: c\n    action: click\n    target: { text: 'Log in' }\n")], storage);
    createTestingView(root, {
      storage,
      text: testingText("en"),
      run: async () => ({
        ok: true,
        report: {
          status: "failed",
          steps: [
            {
              case_key: "heal",
              step_id: "heal-c",
              action: "click",
              title: "click",
              status: "failed",
              result: { heal: { found: true, looked_for: "text='Log in'", suggested: { selector: "#login", fallback: [{ role: "link", name: "Login" }] }, reason: "renamed" } },
            },
          ],
        },
      }),
    });
    const start = [...root.querySelectorAll("button")].find((button) => button.textContent === "Start test session")!;
    start.click();
    await Promise.resolve();
    await Promise.resolve();
    expect(root.textContent).toContain("Heal › click: text='Log in' was not found; suggested selector='#login' (renamed)");
    const use = [...root.querySelectorAll("button")].find((button) => button.textContent === "Use suggested target")!;
    use.click();
    const target = loadProject(storage)[0]!.steps[0]!.target!;
    expect(target.kind).toBe("selector");
    expect(target.value).toBe("#login");
    expect(target.fallback[0]?.name).toBe("Login");
    expect([...root.querySelectorAll("button")].some((button) => button.textContent === "Use suggested target")).toBe(false);
  });

  it("records model I/O in the report only when the switch is on and shows it per step", async () => {
    saveProject([parseCaseYaml("id: t\nname: T\nsteps:\n  - id: a\n    action: ai\n    instruction: Sign in\n")], storage);
    const captured: { request?: TestingRunRequest } = {};
    createTestingView(root, {
      storage,
      text: testingText("en"),
      run: async (request) => {
        captured.request = request;
        return {
          ok: true,
          report: {
            status: "passed",
            steps: [{ case_key: "t", step_id: "t-a", action: "ai", title: "ai", status: "passed", result: { model: [{ purpose: "act", prompt: "page: x\nSign in", response: "done", model: "m" }] } }],
          },
        };
      },
    });
    const label = [...root.querySelectorAll("label.testing-inline")].find((item) => item.textContent?.includes("Record model I/O"))!;
    const toggle = label.querySelector("input") as HTMLInputElement;
    expect(toggle.checked).toBe(false);
    toggle.checked = true;
    toggle.dispatchEvent(new Event("change"));
    expect(loadSession(storage).recordModelIo).toBe(true);
    const start = [...root.querySelectorAll("button")].find((button) => button.textContent === "Start test session")!;
    start.click();
    await Promise.resolve();
    await Promise.resolve();
    expect(captured.request?.session.recordModelIo).toBe(true);
    const details = root.querySelector("details.testing-model-io")!;
    expect(details.textContent).toContain("T › ai · act · m");
    expect(details.querySelector("pre")?.textContent).toContain("page: x\nSign in");
  });

  it("lists per page the controls a run showed but never operated", async () => {
    createTestingView(root, {
      storage,
      text: testingText("en"),
      run: async () => ({
        ok: true,
        report: {
          status: "passed",
          element_coverage: [
            { url: "https://app.test/", seen: 3, operated: 1, missing: [{ selector: "#docs", tag: "a", role: "link", name: "Docs" }] },
            { url: "https://app.test/settings", seen: 2, operated: 2, missing: [] },
          ],
        },
      }),
    });
    const start = [...root.querySelectorAll("button")].find((button) => button.textContent === "Start test session")!;
    start.click();
    await Promise.resolve();
    await Promise.resolve();
    const pages = [...root.querySelectorAll("details.testing-coverage")];
    expect(pages.map((page) => page.querySelector("summary")?.textContent)).toEqual([
      "https://app.test/ · 1/3 controls exercised",
      "https://app.test/settings · 2/2 controls exercised",
    ]);
    expect(pages[0]!.textContent).toContain('link "Docs" · #docs');
    expect(pages[1]!.querySelector("li")).toBeNull();
  });

  it("can be previewed in Chinese", () => {
    saveProject([newTestCase("zh")], storage);
    createTestingView(root, { storage, text: testingText("zh-CN") });
    expect(root.textContent).toContain("openSkydive 测试");
    expect(root.textContent).toContain("测试用例");
    expect(root.textContent).toContain("开始测试会话");
  });
});

function serializedWithId(id: string): string {
  const parsed = parseCaseYaml(SAMPLE);
  return serializeCaseYaml({ ...parsed, id });
}

describe("the live runner events", () => {
  const fixtures = readFileSync(resolve(__dirname, "../protocol/testing.jsonl"), "utf8")
    .split("\n")
    .filter((line) => line.trim() !== "")
    .map((line) => JSON.parse(line) as Record<string, unknown>);

  it("says what every event of the testing protocol means", () => {
    // An event the view does not know falls through to its bare name: the protocol file is the list it must cover.
    expect(fixtures.length).toBeGreaterThanOrEqual(5);
    for (const event of fixtures) {
      expect(describeTestingEvent(event), `unhandled event ${String(event["type"])}`).not.toBe(event["type"]);
    }
  });

  it("names a refusal, a failed exploration and a timed-out case with their reason", () => {
    expect(describeTestingEvent({ type: "safety_refusal", reason: "the action looks risky", instruction: "Submit the order" })).toBe(
      "Refused: Submit the order (the action looks risky)",
    );
    expect(describeTestingEvent({ type: "explore_failed", reason: "browser did not appear" })).toBe("Exploration failed: browser did not appear");
    expect(describeTestingEvent({ type: "case_timeout", case: "login", phase: "steps" })).toBe("Case login timed out during steps");
  });
});

describe("the testing window's look", () => {
  it("styles every part the view builds", () => {
    // The shared stylesheet paints the bar's glass: white text on a transparent body that cannot scroll. A view it
    // never names therefore opens as white labels on a white page, which is what the testing window did until every
    // class it emits was checked against the stylesheet.
    const css = readFileSync(resolve(__dirname, "../src/styles/glass.css"), "utf8");
    expect(css).toContain('[data-view="testing"]');
    const view = readFileSync(resolve(__dirname, "../src/testing/testingView.ts"), "utf8");
    const named = [...view.matchAll(/class(?:Name)?[:=]\s*"([a-z0-9 -]+)"/g)]
      .flatMap((match) => (match[1] ?? "").split(" "))
      .filter((name) => name.startsWith("testing-"));
    expect(named.length).toBeGreaterThan(10);
    const missing = [...new Set(named)].filter((name) => !css.includes(`.${name}`));
    expect(missing).toEqual([]);
  });
});

describe("the allowed-origins field", () => {
  it("shows the shape it actually accepts", () => {
    // A bare "127.0.0.1:8080" names no origin, and the run then refuses every page without saying why the entry failed.
    const root = document.createElement("div");
    createTestingView(root, { storage: memoryStorage(), text: testingText("en") });
    const origins = [...root.querySelectorAll("textarea")].find((node) => node.closest("label")?.textContent?.includes("Allowed origins"));
    expect(origins?.placeholder).toContain("https://");
    expect(origins?.placeholder).toContain("port");
  });
});
