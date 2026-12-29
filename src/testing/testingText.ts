/** Texts for the testing window (English and Simplified Chinese). */
export interface TestingText {
  title: string;
  cases: string;
  newCase: string;
  importYaml: string;
  exportYaml: string;
  form: string;
  yaml: string;
  applyYaml: string;
  save: string;
  saved: string;
  invalidYaml: string;
  caseName: string;
  caseId: string;
  baseUrl: string;
  tags: string;
  priority: string;
  steps: string;
  addStep: string;
  remove: string;
  up: string;
  down: string;
  action: string;
  titleField: string;
  locator: string;
  locatorText: string;
  locatorRole: string;
  locatorSelector: string;
  locatorVisual: string;
  visualNeedsModel: string;
  locatorPoint: string;
  roleName: string;
  pointX: string;
  pointY: string;
  addFallback: string;
  fallback: string;
  textField: string;
  urlField: string;
  keyField: string;
  instructionField: string;
  valueField: string;
  pathField: string;
  secondsField: string;
  nameField: string;
  optional: string;
  checks: string;
  addCheck: string;
  checkKind: string;
  checkValue: string;
  session: string;
  mode: string;
  modeCases: string;
  modeExplore: string;
  modeMixed: string;
  goal: string;
  allowedOrigins: string;
  originsPlaceholder: string;
  maxSeconds: string;
  maxSteps: string;
  maxModelCalls: string;
  maxCost: string;
  backendUrl: string;
  backendToken: string;
  upload: string;
  allowRisky: string;
  sendScreenshots: string;
  recordModelIo: string;
  modelIo: string;
  coverage: string;
  controlsExercised: string;
  keepLearned: string;
  forgetLearned: string;
  learnedTitle: string;
  learnedKept: string;
  learnedRejected: string;
  replays: string;
  useSuggested: string;
  suggestedUsed: string;
  wasNotFound: string;
  suggested: string;
  start: string;
  stop: string;
  loadReport: string;
  report: string;
  findings: string;
  noFindings: string;
  runnerMissing: string;
  project: string;
  description: string;
  variables: string;
  teardown: string;
  setup: string;
  noSelection: string;
}

const EN: TestingText = {
  title: "openSkydive Testing",
  cases: "Test cases",
  newCase: "New case",
  importYaml: "Import YAML",
  exportYaml: "Export YAML",
  form: "Form",
  yaml: "YAML",
  applyYaml: "Apply YAML",
  save: "Save project",
  saved: "Saved locally",
  invalidYaml: "Invalid case",
  caseName: "Case name",
  caseId: "Case ID",
  baseUrl: "Base URL",
  tags: "Tags",
  priority: "Priority",
  steps: "Steps",
  addStep: "Add step",
  remove: "Remove",
  up: "Up",
  down: "Down",
  action: "Action",
  titleField: "Title",
  locator: "Locator",
  locatorText: "Text",
  locatorRole: "Role + name",
  locatorSelector: "CSS selector",
  locatorVisual: "Visual description",
  visualNeedsModel: "A visual target is looked for by the local locate model, which is optional. Without it the step fails with the reason: add a fallback locator.",
  locatorPoint: "Point (x, y in 0..1)",
  roleName: "Accessible name",
  pointX: "X",
  pointY: "Y",
  addFallback: "Add fallback locator",
  fallback: "Fallback",
  textField: "Text",
  urlField: "URL",
  keyField: "Key",
  instructionField: "AI instruction",
  valueField: "Value",
  pathField: "File path",
  secondsField: "Seconds",
  nameField: "Name",
  optional: "Optional",
  checks: "Checks",
  addCheck: "Add check",
  checkKind: "Check type",
  checkValue: "Expected value",
  session: "Test session",
  mode: "Run mode",
  modeCases: "Configured cases",
  modeExplore: "Free exploration",
  modeMixed: "Cases, then exploration",
  goal: "Exploration charter",
  allowedOrigins: "Allowed origins (one per line)",
  originsPlaceholder: "https://app.test\nhttp://127.0.0.1:8080  (scheme and port are part of an origin)",
  maxSeconds: "Time budget (s)",
  maxSteps: "Step budget",
  maxModelCalls: "Model-call budget",
  maxCost: "Cost budget (USD)",
  backendUrl: "Backend URL",
  backendToken: "Project token",
  upload: "Upload results to backend",
  allowRisky: "Allow risky actions (send, delete, pay, submit)",
  sendScreenshots: "Send page screenshots to the model (costs more tokens)",
  recordModelIo: "Record model I/O in the report (page text; never on a page with a password field)",
  modelIo: "Model I/O",
  coverage: "Coverage",
  controlsExercised: "controls exercised",
  keepLearned: "Keep as click target",
  forgetLearned: "Forget learned target",
  learnedTitle: "Learned from this run",
  learnedKept: "Learned target kept in the case",
  learnedRejected: "Could not keep the learned target",
  replays: "Replays",
  useSuggested: "Use suggested target",
  suggestedUsed: "Suggested target written into the step",
  wasNotFound: "was not found;",
  suggested: "suggested",
  start: "Start test session",
  stop: "Stop test session",
  loadReport: "Load report JSON",
  report: "Report / findings",
  findings: "Findings",
  noFindings: "No findings loaded",
  runnerMissing: "The testing runner is not connected in this build. Cases are saved locally and can be exported as YAML.",
  project: "Project",
  description: "Description",
  variables: "Variables",
  teardown: "Teardown",
  setup: "Setup",
  noSelection: "Select or create a test case.",
};

const ZH: TestingText = {
  ...EN,
  title: "openSkydive 测试",
  cases: "测试用例",
  newCase: "新建用例",
  importYaml: "导入 YAML",
  exportYaml: "导出 YAML",
  form: "表单",
  yaml: "YAML",
  applyYaml: "应用 YAML",
  save: "保存项目",
  saved: "已保存到本地",
  invalidYaml: "用例无效",
  caseName: "用例名称",
  caseId: "用例 ID",
  baseUrl: "基础 URL",
  tags: "标签",
  priority: "优先级",
  steps: "步骤",
  addStep: "添加步骤",
  remove: "删除",
  up: "上移",
  down: "下移",
  action: "动作",
  titleField: "标题",
  locator: "定位方式",
  locatorText: "文本",
  locatorRole: "角色 + 名称",
  locatorSelector: "CSS 选择器",
  locatorVisual: "视觉描述",
  visualNeedsModel: "视觉定位由本地 locate 模型完成，它是可选组件。没装时这一步会带上原因失败：请添加兜底定位器。",
  locatorPoint: "坐标（0..1）",
  roleName: "可访问名称",
  pointX: "X",
  pointY: "Y",
  addFallback: "添加兜底定位",
  fallback: "兜底",
  textField: "文本",
  urlField: "URL",
  keyField: "按键",
  instructionField: "AI 指令",
  valueField: "值",
  pathField: "文件路径",
  secondsField: "秒数",
  nameField: "名称",
  optional: "可选步骤",
  checks: "断言",
  addCheck: "添加断言",
  checkKind: "断言类型",
  checkValue: "期望值",
  session: "测试会话",
  mode: "运行模式",
  modeCases: "配置用例",
  modeExplore: "自由探索",
  modeMixed: "先跑用例再自由探索",
  goal: "探索宪章",
  allowedOrigins: "允许的 Origin（每行一个）",
  originsPlaceholder: "https://app.test\nhttp://127.0.0.1:8080（协议和端口都是 Origin 的一部分）",
  maxSeconds: "时间预算（秒）",
  maxSteps: "步骤预算",
  maxModelCalls: "模型调用预算",
  maxCost: "费用预算（USD）",
  backendUrl: "后端地址",
  backendToken: "项目 Token",
  upload: "上传结果到后端",
  allowRisky: "允许风险操作（发送、删除、支付、提交）",
  sendScreenshots: "把页面截图发给模型（消耗更多 token）",
  recordModelIo: "把模型 I/O 记进报告（含页面文本；有密码框的页面一律不记）",
  modelIo: "模型 I/O",
  coverage: "覆盖率",
  controlsExercised: "个控件已操作",
  keepLearned: "保留为点击目标",
  forgetLearned: "忘记学习到的目标",
  learnedTitle: "本次运行学到的",
  learnedKept: "学习到的目标已写入用例",
  learnedRejected: "无法保留学习到的目标",
  replays: "回放",
  useSuggested: "使用建议的目标",
  suggestedUsed: "建议的目标已写入步骤",
  wasNotFound: "没有找到；",
  suggested: "建议改为",
  start: "开始测试会话",
  stop: "停止测试会话",
  loadReport: "载入报告 JSON",
  report: "报告 / 发现",
  findings: "发现",
  noFindings: "尚未载入发现",
  runnerMissing: "当前构建尚未接入测试运行器。用例会保存在本地，并可导出为 YAML。",
  project: "项目",
  description: "描述",
  variables: "变量",
  teardown: "清理步骤",
  setup: "准备步骤",
  noSelection: "请选择或新建测试用例。",
};

export function testingText(tag?: string): TestingText {
  const resolved = tag ?? (typeof document !== "undefined" ? document.documentElement.lang : "") ?? (typeof navigator !== "undefined" ? navigator.language : "");
  return resolved.toLowerCase().startsWith("zh") ? ZH : EN;
}
