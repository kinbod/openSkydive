/** Desktop testing window: YAML/form case editor, exploration session setup, report/findings review. */
import { el, setShown, setText } from "../ui/dom";
import {
  ACTIONS,
  CHECK_KINDS,
  LOCATOR_KINDS,
  PRIORITIES,
  CaseFormatError,
  checkToYaml,
  defaultLocator,
  defaultSession,
  defaultStep,
  describeLocator,
  locatorFromRaw,
  newTestCase,
  parseCaseYaml,
  parseCasesYaml,
  serializeCaseYaml,
  serializeCasesYaml,
  validateCaseText,
  type Action,
  type Check,
  type Locator,
  type LocatorKind,
  type SessionConfig,
  type Step,
  type TestCase,
} from "./caseModel";
import { testingText, type TestingText } from "./testingText";

export const CASES_KEY = "openskydive.testing.cases.v1";
export const SESSION_KEY = "openskydive.testing.session.v1";
export const SELECTED_KEY = "openskydive.testing.selected.v1";

export interface TestingRunRequest {
  cases: TestCase[];
  casesYaml: string;
  session: SessionConfig;
  token: string;
}

export interface TestingUploadRequest {
  report: ReportSummary;
  session: SessionConfig;
  token: string;
}

export interface ReportStep {
  case_key?: string;
  step_id?: string;
  action?: string;
  title?: string;
  status?: string;
  result?: {
    ai?: { replayed?: boolean; replay_error?: string; learned?: { target?: unknown } | null };
    heal?: { found?: boolean; looked_for?: string; suggested?: unknown; reason?: string };
    model?: { purpose?: string; prompt?: string; response?: string; model?: string }[];
  };
}

export interface ReportSummary {
  run_id?: string;
  mode?: string;
  status?: string;
  name?: string;
  summary?: string;
  findings?: { title?: string; severity?: string; confidence?: number; url?: string; expected?: string; actual?: string; data?: { source?: string } }[];
  usage?: { model_calls?: number; cost_usd?: number };
  steps?: ReportStep[];
  /** Per page: the controls a run showed, how many were operated, and the ones nobody touched. */
  element_coverage?: { url: string; seen: number; operated: number; missing: { selector: string; tag?: string; role?: string; name?: string }[] }[];
}

export interface TestingRunResult {
  ok?: boolean;
  report?: ReportSummary;
  summary?: string;
  error?: string;
  upload?: { status?: string; message?: string; artifacts?: number };
}

export interface TestingDeps {
  storage?: Pick<Storage, "getItem" | "setItem">;
  text?: TestingText;
  /** Starts a session in the core/bridge. Without it the view stays in local editing mode. */
  run?: (request: TestingRunRequest) => Promise<TestingRunResult | void>;
  upload?: (request: TestingUploadRequest) => Promise<void>;
  stop?: () => Promise<void>;
  download?: (filename: string, content: string) => void;
  /** Subscribes to live progress events from the bridge runner. */
  subscribe?: (handler: (event: Record<string, unknown>) => void) => void;
}

/** One short line of a live runner event for the session log. */
export function describeTestingEvent(event: Record<string, unknown>): string {
  const text = (name: string): string => (typeof event[name] === "string" ? (event[name] as string) : "");
  switch (text("type")) {
    case "run_started":
      return `Run started (${text("mode") || "testing"})`;
    case "case_started":
      return `Case: ${text("name") || text("case")}`;
    case "step_started":
      return `Step: ${text("title") || text("step")}`;
    case "step_finished":
      return `  ${text("status")}${text("error") ? `: ${text("error")}` : ""}`;
    case "step_retry": {
      const attempt = typeof event["attempt"] === "number" ? String(event["attempt"]) : text("attempt");
      return `  retry #${attempt}${text("error") ? `: ${text("error")}` : ""}`;
    }
    case "assertion":
      return `  ${event["passed"] === false ? "FAIL" : "PASS"} ${text("kind")}: ${text("message") || text("expected")}`;
    case "case_finished":
      return `Case ${text("status")}: ${text("summary")}`;
    case "case_timeout":
      return `Case ${text("case")} timed out${text("phase") ? ` during ${text("phase")}` : ""}`;
    case "explore_started":
      return `Exploring: ${text("goal") || text("charter")}`;
    case "brain_decision":
      return `Brain: ${text("kind")}`;
    case "safety_refusal":
      return `Refused: ${text("instruction")}${text("reason") ? ` (${text("reason")})` : ""}`;
    case "explore_loop": {
      const repeats = typeof event["repeats"] === "number" ? String(event["repeats"]) : text("repeats");
      return `Loop: ${text("instruction")} ×${repeats}`;
    }
    case "finding":
      return `Finding [${text("severity") || "medium"}]: ${text("title")}`;
    case "explore_finished":
      return `Exploration ${text("status")}: ${text("summary")}`;
    case "explore_failed":
      return `Exploration failed: ${text("reason")}`;
    case "run_finished":
      return `Run ${text("status")}: ${text("summary")}`;
    case "run_stopped":
      return "Session stopped";
    default:
      return text("type");
  }
}

/** Loads the locally saved case project, or a starter case on first use. */
export function loadProject(storage: Pick<Storage, "getItem"> = localStorage): TestCase[] {
  const raw = storage.getItem(CASES_KEY);
  if (raw === null) return [newTestCase("first-case")];
  try {
    return parseCasesYaml(raw);
  } catch {
    return [newTestCase("recovered-case")];
  }
}

export function saveProject(cases: readonly TestCase[], storage: Pick<Storage, "setItem"> = localStorage): void {
  storage.setItem(CASES_KEY, serializeCasesYaml(cases));
}

export function loadSession(storage: Pick<Storage, "getItem"> = localStorage): SessionConfig {
  const defaults = defaultSession();
  const raw = storage.getItem(SESSION_KEY);
  if (raw === null) return defaults;
  try {
    return { ...defaults, ...(JSON.parse(raw) as Partial<SessionConfig>) };
  } catch {
    return defaults;
  }
}

export function saveSession(session: SessionConfig, storage: Pick<Storage, "setItem"> = localStorage): void {
  storage.setItem(SESSION_KEY, JSON.stringify(session));
}

function downloadText(deps: TestingDeps, filename: string, content: string): void {
  if (deps.download !== undefined) {
    deps.download(filename, content);
    return;
  }
  const link = document.createElement("a");
  link.href = `data:text/plain;charset=utf-8,${encodeURIComponent(content)}`;
  link.download = filename;
  link.click();
}

function fileText(file: File): Promise<string> {
  if (typeof file.text === "function") return file.text();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(reader.error ?? new Error("could not read file"));
    reader.readAsText(file);
  });
}

function input(value: string, onInput: (next: string) => void, attrs: Record<string, string> = {}): HTMLInputElement {
  const node = el("input", { type: "text", ...attrs });
  node.value = value;
  node.addEventListener("input", () => onInput(node.value));
  return node;
}

function textarea(value: string, onInput: (next: string) => void, attrs: Record<string, string> = {}): HTMLTextAreaElement {
  const node = el("textarea", attrs);
  node.value = value;
  node.addEventListener("input", () => onInput(node.value));
  return node;
}

function field(label: string, control: Node): HTMLElement {
  return el("label", { class: "testing-field" }, [el("span", {}, [label]), control]);
}

function select<T extends string>(value: T, options: readonly T[], onChange: (next: T) => void, labelOf: (value: T) => string = (item) => item): HTMLSelectElement {
  const node = el("select");
  for (const option of options) {
    const item = el("option", { value: option }, [labelOf(option)]);
    item.selected = option === value;
    node.append(item);
  }
  node.addEventListener("change", () => onChange(node.value as T));
  return node;
}

function locatorEditor(
  t: TestingText,
  locator: Locator,
  onChange: (next: Locator) => void,
  onStructure: () => void,
  title = t.locator,
): HTMLElement {
  const wrap = el("div", { class: "testing-locator" });
  wrap.append(field(title, select(locator.kind, LOCATOR_KINDS, (kind) => onChange(defaultLocator(kind)), (kind) => t[`locator${kind[0]!.toUpperCase()}${kind.slice(1)}` as keyof TestingText])));
  const update = (patch: Partial<Locator>) => onChange({ ...locator, ...patch });
  switch (locator.kind) {
    case "text":
      wrap.append(field(t.locatorText, input(locator.value, (value) => update({ value }))));
      break;
    case "role":
      wrap.append(field(t.locatorRole, input(locator.value, (value) => update({ value }))));
      wrap.append(field(t.roleName, input(locator.name ?? "", (name) => update({ name }))));
      break;
    case "selector":
      wrap.append(field(t.locatorSelector, input(locator.value, (value) => update({ value }))));
      break;
    case "visual":
      wrap.append(field(t.locatorVisual, input(locator.value, (value) => update({ value }))), el("p", {}, [t.visualNeedsModel]));
      break;
    case "point":
      wrap.append(
        el("div", { class: "testing-row" }, [
          field(t.pointX, input(String(locator.x ?? 0.5), (value) => update({ x: Number(value) }), { type: "number", min: "0", max: "1", step: "0.01" })),
          field(t.pointY, input(String(locator.y ?? 0.5), (value) => update({ y: Number(value) }), { type: "number", min: "0", max: "1", step: "0.01" })),
        ]),
      );
      break;
  }
  if (locator.fallback.length > 0) {
    for (const [index, fallback] of locator.fallback.entries()) {
      const child = locatorEditor(
        t,
        fallback,
        (next) => {
          const updated = [...locator.fallback];
          updated[index] = next;
          onChange({ ...locator, fallback: updated });
        },
        onStructure,
        `${t.fallback} ${index + 1}`,
      );
      const remove = el("button", { type: "button" }, [t.remove]);
      remove.addEventListener("click", () => onChange({ ...locator, fallback: locator.fallback.filter((_, at) => at !== index) }));
      child.append(remove);
      wrap.append(child);
    }
  }
  const add = el("button", { type: "button" }, [t.addFallback]);
  add.addEventListener("click", () => onChange({ ...locator, fallback: [...locator.fallback, defaultLocator("role")] }));
  wrap.append(add);
  return wrap;
}

function checkEditor(t: TestingText, check: Check, onChange: (next: Check) => void, onRemove: () => void): HTMLElement {
  const row = el("div", { class: "testing-check" });
  row.append(
    field(
      t.checkKind,
      select(
        check.kind as (typeof CHECK_KINDS)[number],
        CHECK_KINDS,
        (kind) => {
          if (kind === "visibleText" || (kind as string) === "textVisible" || kind === "aiVisual") onChange({ kind: kind as "visibleText" | "textVisible" | "aiVisual", value: "" });
          else if (kind === "url" || kind === "title") onChange({ kind, value: "" });
          else if (kind === "elementVisible") onChange({ kind, locator: defaultLocator("text") });
          else onChange({ kind: "elementValue", locator: defaultLocator("text"), value: "" });
        },
      ),
    ),
  );
  if (check.kind === "elementVisible") {
    row.append(locatorEditor(t, check.locator, (locator) => onChange({ ...check, locator }), onRemove, t.locator));
  } else if (check.kind === "elementValue") {
    row.append(locatorEditor(t, check.locator, (locator) => onChange({ ...check, locator }), onRemove, t.locator));
    row.append(field(t.checkValue, input(check.value, (value) => onChange({ ...check, value }))));
  } else {
    const value = typeof check.value === "string" ? check.value : JSON.stringify(check.value);
    row.append(field(t.checkValue, input(value, (next) => onChange({ ...check, value: next }))));
  }
  const remove = el("button", { type: "button" }, [t.remove]);
  remove.addEventListener("click", onRemove);
  row.append(remove);
  return row;
}

function stepEditor(
  t: TestingText,
  step: Step,
  index: number,
  total: number,
  onChange: (next: Step) => void,
  onRemove: () => void,
  onMove: (delta: number) => void,
  onStructure: () => void,
): HTMLElement {
  const card = el("div", { class: "testing-step", "data-step": step.id ?? String(index + 1) });
  const header = el("div", { class: "testing-row" }, [
    el("strong", {}, [`#${index + 1}`]),
    select(step.action, ACTIONS, (action) => {
      const next = defaultStep(action);
      if (step.id !== undefined) next.id = step.id;
      if (step.title !== undefined) next.title = step.title;
      onChange(next);
      onStructure();
    }),
    input(step.title ?? "", (title) => onChange({ ...step, title }), { placeholder: t.titleField }),
    el("button", { type: "button", "data-action": "up" }, [t.up]),
    el("button", { type: "button", "data-action": "down" }, [t.down]),
    el("button", { type: "button", "data-action": "remove" }, [t.remove]),
  ]);
  const buttons = header.querySelectorAll("button");
  buttons[0]!.addEventListener("click", () => onMove(-1));
  buttons[1]!.addEventListener("click", () => onMove(1));
  buttons[2]!.addEventListener("click", onRemove);
  (buttons[0] as HTMLButtonElement).disabled = index === 0;
  (buttons[1] as HTMLButtonElement).disabled = index === total - 1;
  card.append(header);

  if (step.action === "goto") card.append(field(t.urlField, input(step.url ?? "", (url) => onChange({ ...step, url }))));
  if (step.action === "type") card.append(field(t.textField, input(step.text ?? "", (text) => onChange({ ...step, text }))));
  if (step.action === "press") card.append(field(t.keyField, input(step.key ?? "", (key) => onChange({ ...step, key }))));
  // A wait step with an `until` condition is edited in the YAML view; the form only offers the fixed sleep.
  if (step.action === "wait" && step.until === undefined)
    card.append(field(t.secondsField, input(String(step.seconds ?? 1), (value) => onChange({ ...step, seconds: Number(value) }), { type: "number", min: "0", step: "0.1" })));
  if (step.action === "ai") card.append(field(t.instructionField, textarea(step.instruction ?? "", (instruction) => onChange({ ...step, instruction }))));
  if (step.action === "ai" && step.learned !== undefined) {
    const forget = el("button", { type: "button" }, [t.forgetLearned]);
    forget.addEventListener("click", () => {
      const { learned: _drop, ...rest } = step;
      onChange(rest);
      onStructure();
    });
    card.append(el("div", { class: "testing-inline" }, [`${t.replays}: ${describeLocator(step.learned.target)}`, forget]));
  }
  if (step.action === "scroll") {
    card.append(field("Direction", select(step.direction ?? "down", ["up", "down", "left", "right"] as const, (direction) => onChange({ ...step, direction }))));
    card.append(field("Amount", input(String(step.amount ?? 500), (value) => onChange({ ...step, amount: Number(value) }), { type: "number", min: "1" })));
  }
  if (step.action === "select" || step.action === "upload" || step.action === "fixture" || step.action === "download") {
    if (step.action === "select") card.append(field(t.valueField, input(step.value ?? "", (value) => onChange({ ...step, value }))));
    if (step.action === "upload") card.append(field(t.pathField, input(step.path ?? "", (path) => onChange({ ...step, path }))));
    if (step.action === "fixture") card.append(field(t.nameField, input(step.name ?? "", (name) => onChange({ ...step, name }))));
    if (step.action === "download") card.append(field("Save as", input(step.saveAs ?? "", (saveAs) => onChange({ ...step, saveAs }))));
  }
  if (step.target !== undefined || ["click", "type", "select", "upload", "download"].includes(step.action)) {
    const target = step.target ?? defaultLocator("text");
    card.append(
      locatorEditor(
        t,
        target,
        (next) => {
          onChange({ ...step, target: next });
          onStructure();
        },
        onStructure,
      ),
    );
  }
  if (step.action === "assert") {
    const checks = el("div", { class: "testing-checks" }, [el("strong", {}, [t.checks])]);
    for (const [at, check] of step.checks.entries()) {
      checks.append(
        checkEditor(
          t,
          check,
          (next) => {
            const updated = [...step.checks];
            updated[at] = next;
            onChange({ ...step, checks: updated });
            onStructure();
          },
          () => {
            onChange({ ...step, checks: step.checks.filter((_, item) => item !== at) });
            onStructure();
          },
        ),
      );
    }
    const add = el("button", { type: "button" }, [t.addCheck]);
    add.addEventListener("click", () => {
      onChange({ ...step, checks: [...step.checks, { kind: "visibleText", value: "" }] });
      onStructure();
    });
    checks.append(add);
    card.append(checks);
  }
  const optional = el("input", { type: "checkbox" });
  optional.checked = step.optional === true;
  optional.addEventListener("change", () => onChange({ ...step, optional: optional.checked }));
  card.append(el("label", { class: "testing-inline" }, [optional, t.optional]));
  return card;
}

/** Builds the testing window inside `root`. Returns a small handle for tests and main.ts. */
export function createTestingView(root: HTMLElement, deps: TestingDeps = {}): { refresh(): void } {
  const storage = deps.storage ?? localStorage;
  const t = deps.text ?? testingText();
  let cases: TestCase[] = loadProject(storage);
  let session: SessionConfig = loadSession(storage);
  let selected = storage.getItem(SELECTED_KEY);
  if (selected === null || !cases.some((item) => item.id === selected)) selected = cases[0]?.id ?? null;
  let token = "";
  let editorMode: "form" | "yaml" = "form";
  let yamlText = selected === null ? "" : serializeCaseYaml(cases.find((item) => item.id === selected)!);
  let report: ReportSummary | null = null;
  let message = "";
  let yamlArea: HTMLTextAreaElement | null = null;
  let statusLine: HTMLElement | null = null;
  let editorHost: HTMLElement | null = null;
  let reportHost: HTMLElement | null = null;
  let logHost: HTMLElement | null = null;
  const logLines: string[] = [];

  const renderLog = (): void => {
    if (logHost !== null) setText(logHost, logLines.join("\n"));
  };
  deps.subscribe?.((event) => {
    logLines.push(describeTestingEvent(event));
    if (logLines.length > 200) logLines.shift();
    const title = typeof event["title"] === "string" ? event["title"] : "";
    if (title !== "" && (event["type"] === "step_started" || event["type"] === "case_started")) setStatus(title);
    renderLog();
  });

  const selectedCase = (): TestCase | null => cases.find((item) => item.id === selected) ?? null;
  const refreshYaml = (): void => {
    const current = selectedCase();
    yamlText = current === null ? "" : serializeCaseYaml(current);
  };
  const persist = (): void => {
    saveProject(cases, storage);
    saveSession(session, storage);
    if (selected !== null) storage.setItem(SELECTED_KEY, selected);
  };
  const updateCase = (next: TestCase, redraw = false): void => {
    const index = cases.findIndex((item) => item.id === next.id || item.id === selected);
    if (index < 0) return;
    cases[index] = next;
    selected = next.id;
    persist();
    refreshYaml();
    if (redraw) render();
    else if (yamlArea !== null) yamlArea.value = yamlText;
  };

  const setStatus = (text: string): void => {
    message = text;
    if (statusLine !== null) setText(statusLine, text);
  };

  function renderReport(): void {
    if (reportHost === null) return;
    reportHost.replaceChildren();
    reportHost.append(el("h3", {}, [t.report]));
    if (report === null) {
      reportHost.append(el("p", {}, [t.noFindings]));
      return;
    }
    reportHost.append(
      el("p", {}, [
        `${report.name ?? report.run_id ?? "run"} · ${report.status ?? ""}${report.summary ? ` · ${report.summary}` : ""}`,
      ]),
    );
    if (report.usage !== undefined) {
      reportHost.append(el("p", {}, [`model calls: ${report.usage.model_calls ?? 0} · cost: $${(report.usage.cost_usd ?? 0).toFixed(4)}`]));
    }
    const findings = report.findings ?? [];
    const list = el("ul", { class: "testing-findings" });
    if (findings.length === 0) reportHost.append(el("p", {}, [t.noFindings]));
    for (const finding of findings) {
      list.append(
        el("li", {}, [
          el("strong", {}, [`[${finding.severity ?? "medium"}] ${finding.title ?? "Finding"}`]),
          el("div", {}, [finding.url ?? ""]),
          el("div", {}, [finding.data?.source ? `source: ${finding.data.source}` : ""]),
          finding.expected || finding.actual ? el("div", {}, [`expected: ${finding.expected ?? ""} / actual: ${finding.actual ?? ""}`]) : el("span"),
        ]),
      );
    }
    reportHost.append(el("h4", {}, [t.findings]), list);
    // A passed ai step may have learned a deterministic target, and a step whose target went missing may have a
    // suggested replacement; in both cases the person decides whether it goes into the case.
    const ownerStep = (item: ReportStep): { owner: TestCase; at: number; stepId: string } | null => {
      const owner = cases.find((item_case) => item_case.id === item.case_key);
      if (owner === undefined) return null;
      const stepId = (item.step_id ?? "").startsWith(`${owner.id}-`) ? (item.step_id ?? "").slice(owner.id.length + 1) : item.step_id ?? "";
      const at = owner.steps.findIndex((step) => step.id === stepId);
      return at < 0 ? null : { owner, at, stepId };
    };
    const suggestions: HTMLElement[] = [];
    for (const item of report.steps ?? []) {
      const place = ownerStep(item);
      if (place === null) continue;
      const { owner, at, stepId } = place;
      const label = `${owner.name || owner.id} › ${item.title || stepId}`;
      const learned = item.status === "passed" && item.action === "ai" ? item.result?.ai?.learned?.target : undefined;
      if (learned !== undefined && learned !== null && owner.steps[at]!.learned === undefined) {
        const keep = el("button", { type: "button" }, [t.keepLearned]);
        keep.addEventListener("click", () => {
          try {
            const next = [...owner.steps];
            next[at] = { ...next[at]!, learned: { target: locatorFromRaw(learned, "learned.target") } };
            updateCase({ ...owner, steps: next });
            setStatus(t.learnedKept);
          } catch (error) {
            setStatus(`${t.learnedRejected}: ${(error as Error).message}`);
          }
          renderReport();
        });
        suggestions.push(el("li", {}, [label, keep]));
        continue;
      }
      const heal = item.status === "failed" ? item.result?.heal : undefined;
      if (heal?.found !== true || heal.suggested === undefined || heal.suggested === null) continue;
      let suggested: Locator;
      try {
        suggested = locatorFromRaw(heal.suggested, "heal.suggested");
      } catch {
        continue;
      }
      const current = owner.steps[at]!.target;
      if (current !== undefined && current.kind === suggested.kind && current.value === suggested.value) continue;
      const use = el("button", { type: "button" }, [t.useSuggested]);
      use.addEventListener("click", () => {
        const next = [...owner.steps];
        next[at] = { ...next[at]!, target: suggested };
        updateCase({ ...owner, steps: next });
        setStatus(t.suggestedUsed);
        renderReport();
      });
      suggestions.push(
        el("li", {}, [`${label}: ${heal.looked_for ?? ""} ${t.wasNotFound} ${t.suggested} ${describeLocator(suggested)}${heal.reason ? ` (${heal.reason})` : ""}`, use]),
      );
    }
    if (suggestions.length > 0) {
      reportHost.append(el("h4", {}, [t.learnedTitle]), el("ul", { class: "testing-learned" }, suggestions));
    }
    // Per page, the controls the run showed but never operated: a flow nobody tested.
    const pages: HTMLElement[] = [];
    for (const page of report.element_coverage ?? []) {
      const missing = el("ul", {}, (page.missing ?? []).map((item) => el("li", {}, [`${item.role ?? item.tag ?? "element"} "${item.name ?? ""}" · ${item.selector}`])));
      pages.push(
        el("details", { class: "testing-coverage" }, [
          el("summary", {}, [`${page.url} · ${page.operated}/${page.seen} ${t.controlsExercised}`]),
          missing,
        ]),
      );
    }
    if (pages.length > 0) {
      reportHost.append(el("h4", {}, [t.coverage]), el("div", { class: "testing-coverage-pages" }, pages));
    }
    // With the switch on, each step shows what its model calls were asked and answered, for tuning prompts and cost.
    const calls: HTMLElement[] = [];
    for (const item of report.steps ?? []) {
      const place = ownerStep(item);
      const ownerName = place === null ? item.case_key ?? "explore" : place.owner.name || place.owner.id;
      const stepTitle = item.title || (place === null ? item.step_id ?? "" : place.stepId);
      for (const call of item.result?.model ?? []) {
        const body = el("pre", {}, [`${call.prompt ?? ""}\n--- ${call.response ?? ""}`]);
        calls.push(el("details", { class: "testing-model-io" }, [el("summary", {}, [`${ownerName} › ${stepTitle} · ${call.purpose ?? ""} · ${call.model ?? ""}`]), body]));
      }
    }
    if (calls.length > 0) {
      reportHost.append(el("h4", {}, [t.modelIo]), el("div", { class: "testing-model-calls" }, calls));
    }
    if (deps.upload !== undefined && report !== null) {
      const upload = el("button", { type: "button" }, [t.upload]);
      upload.addEventListener("click", async () => {
        try {
          setStatus("Uploading…");
          await deps.upload!({ report: report!, session, token });
          setStatus("Uploaded");
        } catch (error) {
          setStatus(`Upload failed: ${(error as Error).message}`);
        }
      });
      reportHost.append(upload);
    }
  }

  function renderEditor(): void {
    if (editorHost === null) return;
    yamlArea = null;
    editorHost.replaceChildren();
    const current = selectedCase();
    if (current === null) {
      editorHost.append(el("p", {}, [t.noSelection]));
      return;
    }
    const tabs = el("div", { class: "testing-tabs" }, []);
    for (const mode of ["form", "yaml"] as const) {
      const button = el("button", { type: "button", class: mode === editorMode ? "active" : "" }, [mode === "form" ? t.form : t.yaml]);
      button.addEventListener("click", () => {
        if (mode === "yaml") refreshYaml();
        editorMode = mode;
        renderEditor();
      });
      tabs.append(button);
    }
    editorHost.append(tabs);

    if (editorMode === "yaml") {
      const area = textarea(yamlText, (value) => {
        yamlText = value;
      }, { class: "testing-yaml", rows: "24", spellcheck: "false" });
      yamlArea = area;
      const error = el("pre", { class: "testing-error", hidden: "" }, []);
      const apply = el("button", { type: "button" }, [t.applyYaml]);
      apply.addEventListener("click", () => {
        const errors = validateCaseText(yamlText);
        if (errors.length > 0) {
          error.textContent = `${t.invalidYaml}: ${errors.join("; ")}`;
          setShown(error, true);
          return;
        }
        try {
          const parsed = parseCasesYaml(yamlText);
          const first = parsed[0]!;
          const index = cases.findIndex((item) => item.id === current.id);
          if (index >= 0) cases.splice(index, 1, ...parsed);
          else cases.push(...parsed);
          selected = first.id;
          persist();
          refreshYaml();
          setStatus(t.saved);
          renderEditor();
          renderSidebar();
        } catch (caught) {
          error.textContent = `${t.invalidYaml}: ${(caught as Error).message}`;
          setShown(error, true);
        }
      });
      editorHost.append(area, el("div", { class: "testing-row" }, [apply]), error);
      return;
    }

    const form = el("div", { class: "testing-form" });
    form.append(
      el("div", { class: "testing-row" }, [
        field(t.caseName, input(current.name, (name) => updateCase({ ...current, name }))),
        field(t.caseId, input(current.id, (id) => updateCase({ ...current, id }))),
      ]),
    );
    form.append(
      el("div", { class: "testing-row" }, [
        field(t.baseUrl, input(current.baseUrl, (baseUrl) => updateCase({ ...current, baseUrl }))),
        field(t.tags, input(current.tags.join(", "), (tags) => updateCase({ ...current, tags: tags.split(",").map((tag) => tag.trim()).filter((tag) => tag !== "") }))),
        field(t.priority, select(current.priority, PRIORITIES, (priority) => updateCase({ ...current, priority }))),
      ]),
    );
    form.append(field(t.description, input(current.description, (description) => updateCase({ ...current, description }))));

    const stepsHost = el("div", { class: "testing-steps" });
    stepsHost.append(el("h3", {}, [t.steps]));
    current.steps.forEach((step, index) => {
      stepsHost.append(
        stepEditor(
          t,
          step,
          index,
          current.steps.length,
          (next) => updateCase({ ...current, steps: current.steps.map((item, at) => (at === index ? next : item)) }),
          () => {
            updateCase({ ...current, steps: current.steps.filter((_, at) => at !== index) }, true);
          },
          (delta) => {
            const target = index + delta;
            if (target < 0 || target >= current.steps.length) return;
            const next = [...current.steps];
            [next[index], next[target]] = [next[target]!, next[index]!];
            updateCase({ ...current, steps: next }, true);
          },
          () => renderEditor(),
        ),
      );
    });
    const add = el("button", { type: "button" }, [t.addStep]);
    add.addEventListener("click", () => updateCase({ ...current, steps: [...current.steps, defaultStep("click")] }, true));
    stepsHost.append(add);
    form.append(stepsHost);
    editorHost.append(form);
  }

  let sidebarHost: HTMLElement | null = null;
  // eslint-disable-next-line no-inner-declarations
  function renderSidebar(): void {
    if (sidebarHost === null) return;
    sidebarHost.replaceChildren();
    sidebarHost.append(el("h1", {}, [t.title]), el("h2", {}, [t.cases]));
    const list = el("div", { class: "testing-case-list" });
    for (const item of cases) {
      const button = el("button", { type: "button", class: item.id === selected ? "active" : "", "data-case": item.id }, [item.name || item.id]);
      button.addEventListener("click", () => {
        selected = item.id;
        persist();
        refreshYaml();
        renderSidebar();
        renderEditor();
      });
      list.append(button);
    }
    sidebarHost.append(list);
    const actions = el("div", { class: "testing-row" }, []);
    const newCase = el("button", { type: "button" }, [t.newCase]);
    newCase.addEventListener("click", () => {
      const created = newTestCase();
      cases = [...cases, created];
      selected = created.id;
      persist();
      refreshYaml();
      renderSidebar();
      renderEditor();
    });
    actions.append(newCase);
    const exportButton = el("button", { type: "button" }, [t.exportYaml]);
    exportButton.addEventListener("click", () => downloadText(deps, "openskydive-test-cases.yaml", serializeCasesYaml(cases)));
    actions.append(exportButton);
    sidebarHost.append(actions);
    const file = el("input", { type: "file", accept: ".yaml,.yml,text/yaml" });
    file.className = "testing-import";
    file.addEventListener("change", () => {
      const chosen = file.files?.[0];
      if (!chosen) return;
      void fileText(chosen)
        .then((content) => {
          const parsed = parseCasesYaml(content);
          const merged = new Map(cases.map((item) => [item.id, item]));
          for (const item of parsed) merged.set(item.id, item);
          cases = [...merged.values()];
          selected = parsed[0]!.id;
          persist();
          refreshYaml();
          renderSidebar();
          renderEditor();
          setStatus(`Imported ${parsed.length} case(s)`);
        })
        .catch((error: unknown) => setStatus(`${t.invalidYaml}: ${(error as Error).message}`));
    });
    sidebarHost.append(file, statusLine = el("p", { class: "testing-status" }, [message]));
  }

  function renderSession(): HTMLElement {
    const panel = el("section", { class: "testing-session" });
    panel.append(el("h2", {}, [t.session]));
    const setSession = (patch: Partial<SessionConfig>): void => {
      session = { ...session, ...patch };
      persist();
    };
    panel.append(
      field(
        t.mode,
        select(session.mode, ["cases", "explore", "mixed"] as const, (mode) => setSession({ mode }), (mode) => (mode === "cases" ? t.modeCases : mode === "explore" ? t.modeExplore : t.modeMixed)),
      ),
    );
    panel.append(field(t.baseUrl, input(session.baseUrl, (baseUrl) => setSession({ baseUrl }))));
    panel.append(
      el("div", { class: "testing-row" }, [
        field("Browser", select(session.browser, ["chrome", "edge"] as const, (browser) => setSession({ browser }))),
        field("Profile", input(session.profile, (profile) => setSession({ profile }))),
      ]),
    );
    panel.append(field(t.goal, textarea(session.goal, (goal) => setSession({ goal }), { rows: "3" })));
    panel.append(field(t.allowedOrigins, textarea(session.allowedOrigins, (allowedOrigins) => setSession({ allowedOrigins }), { rows: "2", placeholder: t.originsPlaceholder })));
    const budgets = el("div", { class: "testing-row" });
    budgets.append(
      field(t.maxSeconds, input(String(session.maxSeconds), (value) => setSession({ maxSeconds: Number(value) }), { type: "number", min: "1" })),
      field(t.maxSteps, input(String(session.maxSteps), (value) => setSession({ maxSteps: Number(value) }), { type: "number", min: "1" })),
      field(t.maxModelCalls, input(String(session.maxModelCalls), (value) => setSession({ maxModelCalls: Number(value) }), { type: "number", min: "1" })),
      field(t.maxCost, input(String(session.maxCostUsd), (value) => setSession({ maxCostUsd: Number(value) }), { type: "number", min: "0", step: "0.1" })),
    );
    panel.append(budgets);
    panel.append(field(t.backendUrl, input(session.backendUrl, (backendUrl) => setSession({ backendUrl }))));
    panel.append(field(t.backendToken, input("", (value) => { token = value; }, { type: "password", autocomplete: "off", placeholder: "saved token is used if left blank" })));
    const upload = el("input", { type: "checkbox" });
    upload.checked = session.upload;
    upload.addEventListener("change", () => setSession({ upload: upload.checked }));
    panel.append(el("label", { class: "testing-inline" }, [upload, t.upload]));
    const risky = el("input", { type: "checkbox" });
    risky.checked = session.allowRisky;
    risky.addEventListener("change", () => setSession({ allowRisky: risky.checked }));
    panel.append(el("label", { class: "testing-inline" }, [risky, t.allowRisky]));
    const screenshots = el("input", { type: "checkbox" });
    screenshots.checked = session.sendScreenshots;
    screenshots.addEventListener("change", () => setSession({ sendScreenshots: screenshots.checked }));
    panel.append(el("label", { class: "testing-inline" }, [screenshots, t.sendScreenshots]));
    const modelIo = el("input", { type: "checkbox" });
    modelIo.checked = session.recordModelIo;
    modelIo.addEventListener("change", () => setSession({ recordModelIo: modelIo.checked }));
    panel.append(el("label", { class: "testing-inline" }, [modelIo, t.recordModelIo]));

    const start = el("button", { type: "button", class: "testing-start" }, [t.start]);
    start.addEventListener("click", async () => {
      if (deps.run === undefined) {
        setStatus(t.runnerMissing);
        return;
      }
      try {
        setStatus("Running…");
        const result = await deps.run({ cases, casesYaml: serializeCasesYaml(cases), session, token });
        if (result && result.report) {
          report = result.report;
          renderReport();
        }
        const uploadStatus = result?.upload?.status;
        setStatus(
          result === undefined
            ? "Session requested"
            : uploadStatus === "uploaded"
              ? `Uploaded · ${result.summary ?? result.report?.summary ?? "done"}`
              : `${result.summary ?? result.report?.summary ?? "Run finished"}${uploadStatus === "pending" ? ` · upload ${result.upload?.message ?? "pending"}` : ""}`,
        );
      } catch (error) {
        setStatus(`Could not start: ${(error as Error).message}`);
      }
    });
    // The two actions stay at the bottom of the panel as it scrolls: starting a session is what the person
    // came here for, and it should not need a scroll to reach.
    const actions = el("div", { class: "testing-actions" }, [start]);
    panel.append(actions);
    if (deps.stop !== undefined) {
      const stop = el("button", { type: "button", class: "testing-stop" }, [t.stop]);
      stop.addEventListener("click", async () => {
        try {
          await deps.stop!();
          setStatus("Stopping…");
        } catch (error) {
          setStatus(`Could not stop: ${(error as Error).message}`);
        }
      });
      actions.append(stop);
    }

    const reportInput = el("input", { type: "file", accept: ".json,application/json" });
    reportInput.addEventListener("change", () => {
      const chosen = reportInput.files?.[0];
      if (!chosen) return;
      void fileText(chosen)
        .then((content) => {
          report = JSON.parse(content) as ReportSummary;
          renderReport();
        })
        .catch((error: unknown) => setStatus(`Could not load report: ${(error as Error).message}`));
    });
    panel.append(field(t.loadReport, reportInput));
    logHost = el("pre", { class: "testing-log" });
    panel.append(logHost);
    renderLog();
    return panel;
  }

  function render(): void {
    persist();
    root.replaceChildren();
    const shell = el("div", { class: "testing-view" });
    sidebarHost = el("aside", { class: "testing-sidebar" });
    editorHost = el("main", { class: "testing-editor" });
    const sessionHost = el("section", { class: "testing-session-host" });
    reportHost = el("section", { class: "testing-report" });
    renderSidebar();
    renderEditor();
    sessionHost.append(renderSession());
    renderReport();
    shell.append(sidebarHost, editorHost, sessionHost, reportHost);
    root.append(shell);
  }

  const refresh = (): void => {
    cases = loadProject(storage);
    session = loadSession(storage);
    selected = storage.getItem(SELECTED_KEY);
    if (selected === null || !cases.some((item) => item.id === selected)) selected = cases[0]?.id ?? null;
    refreshYaml();
    render();
  };

  render();
  return { refresh };
}
