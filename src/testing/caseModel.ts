/** Test case model and YAML serialization shared by the testing window's form and YAML editor. */
import { parse, stringify } from "yaml";

export type LocatorKind = "text" | "role" | "selector" | "visual" | "point";
export type Action = "goto" | "wait" | "refresh" | "click" | "type" | "press" | "scroll" | "select" | "upload" | "download" | "ai" | "assert" | "fixture";

export interface Locator {
  kind: LocatorKind;
  value: string;
  name?: string;
  exact?: boolean;
  nth?: number;
  x?: number;
  y?: number;
  fallback: Locator[];
}

export interface Step {
  id?: string;
  action: Action;
  title?: string;
  url?: string;
  target?: Locator;
  text?: string;
  key?: string;
  instruction?: string;
  checks: Check[];
  seconds?: number;
  direction?: string;
  amount?: number;
  value?: string;
  path?: string;
  saveAs?: string;
  name?: string;
  timeout?: number;
  optional?: boolean;
  /** A wait step ends once every condition holds, instead of sleeping a fixed time. */
  until?: WaitUntil;
  /** How many times a failed step is run again; a pass on a later attempt is flaky. */
  retries?: number;
  /** A target an ai step learned from a passed run; the runner tries it before asking the model. */
  learned?: { target: Locator };
}

export type WaitUntil = {
  url?: string | { contains?: string; equals?: string; regex?: string };
  text?: string;
  selector?: string;
};

export type Check =
  | { kind: "url" | "title"; value: string | { contains?: string; equals?: string; regex?: string } }
  | { kind: "visibleText" | "textVisible"; value: string; exact?: boolean }
  | { kind: "elementVisible"; locator: Locator }
  | { kind: "elementValue"; locator: Locator; value: string; exact?: boolean }
  | { kind: "aiVisual"; value: string };

export interface TestCase {
  version: 1;
  id: string;
  name: string;
  description: string;
  tags: string[];
  priority: string;
  baseUrl: string;
  browser: string;
  profile: string;
  variables: Record<string, string>;
  setup: Step[];
  steps: Step[];
  teardown: Step[];
  timeout?: number;
  onFailure: "stop" | "continue";
}

export interface SessionConfig {
  mode: "cases" | "explore" | "mixed";
  baseUrl: string;
  browser: string;
  profile: string;
  goal: string;
  allowedOrigins: string;
  maxSeconds: number;
  maxSteps: number;
  maxModelCalls: number;
  maxCostUsd: number;
  backendUrl: string;
  upload: boolean;
  allowRisky: boolean;
  /** Send page screenshots to the model for exploration and aiVisual checks; costs tokens and can show test data. */
  sendScreenshots: boolean;
  /** Keep what each model call was asked and answered in the report; page text ends up in the report. */
  recordModelIo: boolean;
}

export const ACTIONS: readonly Action[] = ["goto", "click", "type", "press", "wait", "scroll", "select", "upload", "download", "refresh", "ai", "assert", "fixture"];
export const LOCATOR_KINDS: readonly LocatorKind[] = ["text", "role", "selector", "visual", "point"];
export const CHECK_KINDS = ["visibleText", "url", "title", "elementVisible", "elementValue", "aiVisual"] as const;
export const PRIORITIES = ["P0", "P1", "P2", "P3"] as const;

export class CaseFormatError extends Error {
  constructor(message: string, readonly path = "") {
    super(path === "" ? message : `${path}: ${message}`);
    this.name = "CaseFormatError";
  }
}

const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === "object" && value !== null && !Array.isArray(value);
function need(condition: boolean, message: string, path: string): asserts condition {
  if (!condition) throw new CaseFormatError(message, path);
}
const text = (value: unknown): value is string => typeof value === "string";

export function defaultLocator(kind: LocatorKind = "text"): Locator {
  if (kind === "point") return { kind, value: "", x: 0.5, y: 0.5, fallback: [] };
  if (kind === "role") return { kind, value: "button", name: "", fallback: [] };
  return { kind, value: "", fallback: [] };
}

export function defaultStep(action: Action = "click"): Step {
  const step: Step = { action, checks: [] };
  if (action === "click" || action === "type" || action === "select" || action === "upload" || action === "download") step.target = defaultLocator("text");
  if (action === "type" || action === "press" || action === "goto" || action === "ai") step.title = action;
  if (action === "goto") step.url = "/";
  if (action === "assert") step.checks = [{ kind: "visibleText", value: "" }];
  return step;
}

export function newTestCase(id = `case-${Date.now().toString(36)}`): TestCase {
  return {
    version: 1,
    id,
    name: "New test case",
    description: "",
    tags: [],
    priority: "P2",
    baseUrl: "",
    browser: "chrome",
    profile: "fresh",
    variables: {},
    setup: [],
    steps: [defaultStep("goto")],
    teardown: [],
    onFailure: "stop",
  };
}

export function defaultSession(): SessionConfig {
  return {
    mode: "mixed",
    baseUrl: "",
    browser: "chrome",
    profile: "fresh",
    goal: "Explore the most important user flows and look for bugs",
    allowedOrigins: "",
    maxSeconds: 300,
    maxSteps: 40,
    maxModelCalls: 80,
    maxCostUsd: 1,
    backendUrl: "http://127.0.0.1:8080",
    upload: true,
    allowRisky: false,
    sendScreenshots: false,
    recordModelIo: false,
  };
}

export function locatorFromRaw(raw: unknown, path: string): Locator {
  need(isRecord(raw), "must be a mapping", path);
  const known = new Set(["text", "role", "selector", "visual", "point", "name", "exact", "nth", "fallback"]);
  for (const key of Object.keys(raw)) need(known.has(key), `unknown field: ${key}`, path);
  const kinds = LOCATOR_KINDS.filter((kind) => kind in raw);
  need(kinds.length === 1, "must name exactly one locator: text, role, selector, visual or point", path);
  const kind = kinds[0]!;
  const fallbackRaw = raw["fallback"] ?? [];
  need(Array.isArray(fallbackRaw), "fallback must be a list of locators", `${path}.fallback`);
  const fallback = fallbackRaw.map((item, index) => locatorFromRaw(item, `${path}.fallback[${index}]`));
  if (kind === "point") {
    const point = raw["point"];
    need(isRecord(point), "point must be a mapping with x and y", `${path}.point`);
    const x = point["x"];
    const y = point["y"];
    need(typeof x === "number" && x >= 0 && x <= 1, "x must be between 0 and 1", `${path}.point.x`);
    need(typeof y === "number" && y >= 0 && y <= 1, "y must be between 0 and 1", `${path}.point.y`);
    return { kind, value: "", x, y, fallback };
  }
  const value = raw[kind];
  need(typeof value === "string" && value.trim() !== "", `${kind} must not be empty`, `${path}.${kind}`);
  const locator: Locator = { kind, value, fallback };
  const name = raw["name"];
  if (name !== undefined) {
    need(typeof name === "string", "name must be a string", `${path}.name`);
    if (kind === "role") locator.name = name;
  }
  const exact = raw["exact"];
  if (exact !== undefined) {
    need(typeof exact === "boolean", "exact must be true or false", `${path}.exact`);
    if (kind === "text") locator.exact = exact;
  }
  const nth = raw["nth"];
  if (nth !== undefined) {
    need(typeof nth === "number" && Number.isInteger(nth) && nth >= 0, "nth must be a non-negative integer", `${path}.nth`);
    locator.nth = nth;
  }
  locator.fallback = fallback;
  return locator;
}

/** One line for a person: the locator the runner will try, in the same words the report uses. */
export function describeLocator(locator: Locator): string {
  if (locator.kind === "point") return `point=(${locator.x ?? 0.5}, ${locator.y ?? 0.5})`;
  return `${locator.kind}='${locator.value}'${locator.kind === "role" && locator.name ? ` name='${locator.name}'` : ""}`;
}

export function locatorToYaml(locator: Locator): Record<string, unknown> {
  const out: Record<string, unknown> = locator.kind === "point" ? { point: { x: locator.x ?? 0.5, y: locator.y ?? 0.5 } } : { [locator.kind]: locator.value };
  if (locator.kind === "role" && locator.name) out["name"] = locator.name;
  if (locator.exact) out["exact"] = true;
  if (locator.nth) out["nth"] = locator.nth;
  if (locator.fallback.length > 0) out["fallback"] = locator.fallback.map(locatorToYaml);
  return out;
}

function checkFromRaw(raw: unknown, path: string): Check {
  need(isRecord(raw), "must be a mapping", path);
  const keys = Object.keys(raw);
  need(keys.length === 1, "a check must have exactly one kind", path);
  const kind = keys[0]!;
  const value = raw[kind];
  if (kind === "url" || kind === "title") {
    if (isRecord(value)) {
      const allowed = ["contains", "equals", "regex"];
      need(Object.keys(value).length === 1 && Object.keys(value).every((key) => allowed.includes(key)), "url/title check takes one of equals, contains or regex", `${path}.${kind}`);
      const matcher = Object.keys(value)[0]!;
      const expected = value[matcher];
      need(typeof expected === "string", `${matcher} must be a string`, `${path}.${kind}`);
      return { kind, value: value as { contains?: string; equals?: string; regex?: string } };
    }
    need(typeof value === "string", `${kind} must be a string`, `${path}.${kind}`);
    return { kind, value };
  }
  if (kind === "visibleText" || kind === "textVisible") {
    if (isRecord(value)) {
      const expected = value["value"];
      need(typeof expected === "string", "visibleText value must be a string", `${path}.${kind}.value`);
      need(value["exact"] === undefined || typeof value["exact"] === "boolean", "exact must be true or false", `${path}.${kind}.exact`);
      return { kind, value: expected, ...(value["exact"] === true ? { exact: true } : {}) };
    }
    need(typeof value === "string" && value !== "", `${kind} must be a string`, `${path}.${kind}`);
    return { kind, value };
  }
  if (kind === "elementVisible") return { kind, locator: locatorFromRaw(value, `${path}.${kind}`) };
  if (kind === "elementValue") {
    need(isRecord(value), "elementValue needs target and value", `${path}.${kind}`);
    const expected = value["value"];
    need(typeof expected === "string" || typeof expected === "number" || typeof expected === "boolean", "elementValue needs a value", `${path}.${kind}.value`);
    need(value["exact"] === undefined || typeof value["exact"] === "boolean", "exact must be true or false", `${path}.${kind}.exact`);
    return {
      kind,
      locator: locatorFromRaw(value["target"], `${path}.${kind}.target`),
      value: String(expected),
      ...(value["exact"] === false ? { exact: false } : {}),
    };
  }
  if (kind === "aiVisual") {
    need(typeof value === "string" && value !== "", "aiVisual must be a string", `${path}.${kind}`);
    return { kind, value };
  }
  throw new CaseFormatError(`unknown check '${kind}'`, path);
}

export function checkToYaml(check: Check): Record<string, unknown> {
  switch (check.kind) {
    case "url":
    case "title":
      return { [check.kind]: check.value };
    case "visibleText":
    case "textVisible":
      return { [check.kind]: check.exact ? { value: check.value, exact: true } : check.value };
    case "elementVisible":
      return { elementVisible: locatorToYaml(check.locator) };
    case "elementValue":
      return { elementValue: { target: locatorToYaml(check.locator), value: check.value, ...(check.exact === false ? { exact: false } : {}) } };
    case "aiVisual":
      return { aiVisual: check.value };
  }
}

const TARGET_ACTIONS: readonly Action[] = ["click", "select", "upload", "download"];
const REQUIRED_TEXT: Partial<Record<Action, string>> = { goto: "url", type: "text", press: "key", ai: "instruction" };

function waitUntilFromRaw(raw: unknown, path: string): WaitUntil {
  need(isRecord(raw), "until must be a mapping", path);
  const until: WaitUntil = {};
  for (const key of Object.keys(raw)) need(["url", "text", "selector"].includes(key), `unknown field: ${key}`, path);
  need(Object.keys(raw).length > 0, "until needs at least one of url, text or selector", path);
  if (raw["url"] !== undefined) {
    const value = raw["url"];
    if (isRecord(value)) {
      const keys = Object.keys(value);
      need(keys.length === 1 && ["contains", "equals", "regex"].includes(keys[0]!), "url takes one of equals, contains or regex", `${path}.url`);
      need(typeof value[keys[0]!] === "string", "url condition must be a string", `${path}.url`);
      until.url = value as NonNullable<WaitUntil["url"]>;
    } else {
      need(typeof value === "string", "url must be a string", `${path}.url`);
      until.url = value;
    }
  }
  for (const key of ["text", "selector"] as const) {
    const value = raw[key];
    if (value !== undefined) {
      need(typeof value === "string" && value !== "", `${key} must be a non-empty string`, `${path}.${key}`);
      until[key] = value;
    }
  }
  return until;
}

function stepFromRaw(raw: unknown, index: number, path: string): Step {
  need(isRecord(raw), "must be a mapping", path);
  const action = raw["action"];
  need(typeof action === "string" && (ACTIONS as readonly string[]).includes(action), `unknown action '${String(action)}'`, `${path}.action`);
  const step: Step = { action: action as Action, checks: [] };
  for (const key of ["id", "title", "url", "text", "key", "instruction", "value", "path", "saveAs", "name", "direction"] as const) {
    const value = raw[key];
    if (value !== undefined) {
      need(typeof value === "string", `${key} must be a string`, `${path}.${key}`);
      step[key] = value as string;
    }
  }
  if (step.id !== undefined) need(/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(step.id), "id contains unsupported characters", `${path}.id`);
  if (step.id === undefined) step.id = `step-${index}`;
  if (raw["target"] !== undefined) step.target = locatorFromRaw(raw["target"], `${path}.target`);
  if (raw["timeout"] !== undefined) {
    need(typeof raw["timeout"] === "number" && raw["timeout"] >= 0, "timeout must be a number", `${path}.timeout`);
    step.timeout = raw["timeout"];
  }
  if (raw["optional"] !== undefined) {
    need(typeof raw["optional"] === "boolean", "optional must be true or false", `${path}.optional`);
    step.optional = raw["optional"];
  }
  if (raw["retries"] !== undefined) {
    need(typeof raw["retries"] === "number" && Number.isInteger(raw["retries"]) && raw["retries"] >= 0, "retries must be a whole number of 0 or more", `${path}.retries`);
    step.retries = raw["retries"];
  }
  if (raw["until"] !== undefined) {
    need(step.action === "wait", "until is only for wait steps", `${path}.until`);
    step.until = waitUntilFromRaw(raw["until"], `${path}.until`);
  }
  if (raw["learned"] !== undefined) {
    need(step.action === "ai", "learned is only for ai steps", `${path}.learned`);
    const learned = raw["learned"];
    need(isRecord(learned) && Object.keys(learned).length === 1 && learned["target"] !== undefined, "learned must have exactly one field: target", `${path}.learned`);
    step.learned = { target: locatorFromRaw(learned["target"], `${path}.learned.target`) };
  }
  for (const key of ["seconds", "amount"] as const) {
    const value = raw[key];
    if (value !== undefined) {
      need(typeof value === "number", `${key} must be a number`, `${path}.${key}`);
      step[key] = value;
    }
  }
  if (raw["value"] !== undefined && step.value === undefined && typeof raw["value"] === "number") step.value = String(raw["value"]);
  if (raw["checks"] !== undefined) {
    // A check on a step that acts would run after the action was sent, and a retry would send it again.
    need(step.action === "assert", "checks are only allowed on assert steps", `${path}.checks`);
    need(Array.isArray(raw["checks"]) && raw["checks"].length > 0, "checks must be a non-empty list", `${path}.checks`);
    step.checks = raw["checks"].map((item, at) => checkFromRaw(item, `${path}.checks[${at}]`));
  }
  if (TARGET_ACTIONS.includes(step.action)) need(step.target !== undefined, `${step.action} needs target`, `${path}.target`);
  const required = REQUIRED_TEXT[step.action];
  if (required !== undefined) need(typeof step[required as keyof Step] === "string" && String(step[required as keyof Step]) !== "", `${step.action} needs ${required}`, `${path}.${required}`);
  if (step.action === "assert") need(step.checks.length > 0, "assert needs at least one check", `${path}.checks`);
  if (step.action === "wait" && step.seconds !== undefined && step.until !== undefined) need(false, "wait uses either until or seconds, not both", `${path}.until`);
  if (step.action === "wait" && step.seconds === undefined && step.until === undefined) step.seconds = 1;
  if (step.action === "fixture") need(typeof step.name === "string" && step.name !== "", "fixture needs name", `${path}.name`);
  return step;
}

export function stepToYaml(step: Step): Record<string, unknown> {
  const out: Record<string, unknown> = { id: step.id, action: step.action };
  for (const key of ["title", "url", "text", "key", "instruction", "value", "path", "saveAs", "name", "direction"] as const) {
    if (step[key] !== undefined && step[key] !== "") out[key] = step[key];
  }
  if (step.target !== undefined) out["target"] = locatorToYaml(step.target);
  if (step.checks.length > 0) out["checks"] = step.checks.map(checkToYaml);
  if (step.seconds !== undefined) out["seconds"] = step.seconds;
  if (step.amount !== undefined) out["amount"] = step.amount;
  if (step.timeout !== undefined) out["timeout"] = step.timeout;
  if (step.optional) out["optional"] = true;
  if (step.until !== undefined) out["until"] = step.until;
  if (step.retries !== undefined) out["retries"] = step.retries;
  if (step.learned !== undefined) out["learned"] = { target: locatorToYaml(step.learned.target) };
  return out;
}

function caseFromRaw(raw: unknown, path: string): TestCase {
  need(isRecord(raw), "must be a mapping", path);
  need((raw["version"] ?? 1) === 1, "unsupported case version (expected 1)", `${path}.version`);
  need(text(raw["id"]) && /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(raw["id"]), "id is required", `${path}.id`);
  need(text(raw["name"]) && raw["name"].trim() !== "", "name is required", `${path}.name`);
  const tagsRaw = raw["tags"] ?? [];
  need(Array.isArray(tagsRaw) && tagsRaw.every(text), "tags must be a list of strings", `${path}.tags`);
  const variablesRaw = raw["variables"] ?? {};
  need(isRecord(variablesRaw), "variables must be a mapping", `${path}.variables`);
  const variables: Record<string, string> = {};
  for (const [key, value] of Object.entries(variablesRaw)) variables[key] = String(value);
  const group = (name: string, required: boolean): Step[] => {
    const items = raw[name];
    if (items === undefined) {
      if (required) throw new CaseFormatError("steps are required", `${path}.${name}`);
      return [];
    }
    need(Array.isArray(items), "must be a list of steps", `${path}.${name}`);
    if (required) need(items.length > 0, "must contain at least one step", `${path}.${name}`);
    return items.map((item, index) => stepFromRaw(item, index + 1, `${path}.${name}[${index}]`));
  };
  const setup = group("setup", false);
  const steps = group("steps", true);
  const teardown = group("teardown", false);
  const ids = [...setup, ...steps, ...teardown].map((step) => step.id);
  const duplicate = ids.find((id, at) => ids.indexOf(id) !== at);
  need(duplicate === undefined, `duplicate step id: ${duplicate}`, path);
  const priority = raw["priority"] ?? "P2";
  need(typeof priority === "string" && (PRIORITIES as readonly string[]).includes(priority), "priority must be P0, P1, P2 or P3", `${path}.priority`);
  const onFailure = raw["onFailure"] ?? raw["on_failure"] ?? "stop";
  need(onFailure === "stop" || onFailure === "continue", "onFailure must be stop or continue", `${path}.onFailure`);
  return {
    version: 1,
    id: raw["id"],
    name: raw["name"],
    description: text(raw["description"]) ? raw["description"] : "",
    tags: [...tagsRaw],
    priority,
    baseUrl: text(raw["baseUrl"]) ? raw["baseUrl"] : text(raw["base_url"]) ? raw["base_url"] : "",
    browser: text(raw["browser"]) ? raw["browser"] : "chrome",
    profile: text(raw["profile"]) ? raw["profile"] : "fresh",
    variables,
    setup,
    steps,
    teardown,
    ...(typeof raw["timeout"] === "number" ? { timeout: raw["timeout"] } : {}),
    onFailure,
  };
}

export function caseToYaml(testCase: TestCase): Record<string, unknown> {
  const out: Record<string, unknown> = { version: 1, id: testCase.id, name: testCase.name };
  if (testCase.description !== "") out["description"] = testCase.description;
  if (testCase.tags.length > 0) out["tags"] = [...testCase.tags];
  if (testCase.priority !== "P2") out["priority"] = testCase.priority;
  if (testCase.baseUrl !== "") out["baseUrl"] = testCase.baseUrl;
  if (testCase.browser !== "chrome") out["browser"] = testCase.browser;
  if (testCase.profile !== "fresh") out["profile"] = testCase.profile;
  if (Object.keys(testCase.variables).length > 0) out["variables"] = { ...testCase.variables };
  if (testCase.setup.length > 0) out["setup"] = testCase.setup.map(stepToYaml);
  out["steps"] = testCase.steps.map(stepToYaml);
  if (testCase.teardown.length > 0) out["teardown"] = testCase.teardown.map(stepToYaml);
  if (testCase.timeout !== undefined) out["timeout"] = testCase.timeout;
  if (testCase.onFailure !== "stop") out["onFailure"] = testCase.onFailure;
  return out;
}

export function parseCasesYaml(source: string): TestCase[] {
  let document: unknown;
  try {
    document = parse(source);
  } catch (error) {
    throw new CaseFormatError(`invalid YAML: ${(error as Error).message}`);
  }
  if (isRecord(document) && "cases" in document) {
    need(Array.isArray(document["cases"]), "cases must be a list", "cases");
    return document["cases"].map((item, index) => caseFromRaw(item, `cases[${index}]`));
  }
  if (Array.isArray(document)) return document.map((item, index) => caseFromRaw(item, `cases[${index}]`));
  return [caseFromRaw(document, "case")];
}

export function parseCaseYaml(source: string): TestCase {
  const cases = parseCasesYaml(source);
  if (cases.length !== 1) throw new CaseFormatError(`expected one case, found ${cases.length}`);
  return cases[0]!;
}

export function serializeCaseYaml(testCase: TestCase): string {
  return stringify(caseToYaml(testCase), { lineWidth: 0 });
}

export function serializeCasesYaml(cases: readonly TestCase[]): string {
  return cases.length === 1 ? serializeCaseYaml(cases[0]!) : stringify({ cases: cases.map(caseToYaml) }, { lineWidth: 0 });
}

/** Validation errors for editor feedback; an empty list means the YAML is valid. */
export function validateCaseText(source: string): string[] {
  try {
    parseCasesYaml(source);
    return [];
  } catch (error) {
    return [(error as Error).message];
  }
}

/** Replace `{{name}}` in a step or case document (the UI previews what the runner will use). */
export function substituteVariables(value: unknown, variables: Readonly<Record<string, string>>): unknown {
  if (typeof value === "string") return value.replace(/\{\{\s*([A-Za-z_][A-Za-z0-9_.-]*)\s*\}\}/g, (all, name: string) => variables[name] ?? all);
  if (Array.isArray(value)) return value.map((item) => substituteVariables(item, variables));
  if (isRecord(value)) return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, substituteVariables(item, variables)]));
  return value;
}
