[← openSkydive](../README.md) · [全部指南](README.md)

# AI 网页测试：操作手册

这份手册讲**怎么用**：打开窗口、写用例、跑会话、看报告、在命令行里跑。
想知道**实现了什么、验证到哪一步**，看开发文档 [AI Web testing](testing.md)。

## 1. 它能做什么

它在 openSkydive 的真实桌面 agent 之上做网页测试，有两种模式，共用同一个浏览器、同一套安全检查、同一种报告格式：

- **配置用例**：用 YAML 或表单写好的用例。步骤分两类——确定性操作（打开、点击、输入、按键、断言……）和 AI 步骤（一句自然语言指令，交给桌面 agent 完成）。
- **自由探索**：给一个目标（手册里叫“宪章”），模型自己看页面、决定下一步、动手，同时记录覆盖率、控制台与网络错误，以及它自己报告的疑点，并附截图作为证据。

所有操作都是**真实输入**：它打开一个专用的 Chrome/Edge 窗口，用真实的鼠标和键盘，而不是往 DOM 里塞事件。所以它能测出只有真人点得出来的问题，代价是运行期间你不能碰鼠标键盘。

## 2. 开始之前

1. **构建输入驱动**。Windows 运行 `scripts/setup-agent.ps1`，macOS/Linux 运行 `scripts/setup-agent.sh`。没有驱动时，会话会在打开浏览器之前失败，并留下一份 `failed` 报告（报告不会凭空消失）。
2. **配置模型**。测试会话沿用你在 openSkydive 设置里配好的模型（provider、API 地址、模型名、密钥）。只跑不含 `ai` 步骤、`aiVisual` 断言和自由探索的用例时，完全不需要模型。
3. **准备一个能测的站点**。本地起个服务，或用一个你有权测试的地址。记住它的 Origin，比如 `http://127.0.0.1:3000`——Origin 包含协议和端口，`http` 和 `https` 是两个不同的条目。

## 3. 第一次运行

1. 托盘菜单 → **测试…**（英文界面是 **Testing…**）。窗口标题是“openSkydive 测试”。开发调试时也可以用 `--open-testing` 启动参数直接打开。
2. 在 **用例列表** 点 **新建用例**，填 **用例名称** 和 **基础 URL**（例如 `http://127.0.0.1:3000`）。
3. 加三个步骤：`goto` 打开 `/`；`click` 点一个按钮，定位方式先选 **文本**；`assert` 加一条 **visibleText** 断言，填页面上应该出现的文字。
4. 在 **测试会话** 里，**运行模式** 选 **配置用例**；**允许的 Origin** 留空即可——留空时自动取用例的基础 URL。
5. 点 **开始测试会话**。会弹出一个专用浏览器窗口，**这期间不要动鼠标和键盘**。窗口里的日志逐行显示每个步骤的状态。
6. 运行结束后在 **报告 / 发现** 看结果：每一步的成功与失败、断言明细、失败时的截图、每个页面的控件覆盖率。

## 4. 测试窗口的四个区域

窗口是一个工作台。够宽时（≥1240px）分三栏，各自独立滚动：**用例列表**在左，**用例编辑器**占中间，右栏上方是**测试会话**、下方是**报告 / 发现**；开始与停止按钮钉在会话栏底部。窗口窄于这个宽度时，四块自上而下排成一列，整页滚动。

![测试窗口：用例、编辑器、会话与报告](../assets/testing/window.png)

*一次真实运行之后的测试窗口：左边是用例，中间是正在编辑的用例与它的断言，右边上方是会话设置、下方是报告与控件覆盖率。*

| 区域 | 内容 |
| --- | --- |
| 用例列表 | **新建用例**、**导入 YAML**、**导出 YAML**、**保存项目**。用例存在本地，YAML 可以进版本库。 |
| 用例编辑器 | **表单** 与 **YAML** 两个标签，随时切换；YAML 改完点 **应用 YAML**，无效时会指出是哪一步。步骤可增删、上下移动。 |
| 测试会话 | 运行模式、探索宪章、允许的 Origin、四个预算、后端地址与项目 Token、三个开关。详见 4.2。 |
| 报告 / 发现 | 实时日志（保留最近 200 行）、每步结果与断言、**覆盖率**、**模型 I/O**、**本次运行学到的**、**建议改为**。也能 **载入报告 JSON** 回看历史报告。 |

界面语言跟随应用语言，中英文都有。

### 4.1 用例的字段

**用例名称**、**用例 ID**（字母数字和 `.` `_` `-`）、**基础 URL**、**标签**、**优先级**（P0–P3）、**描述**、**变量**，以及三组步骤：**准备步骤**、**步骤**、**清理步骤**。

变量写成 `{{名字}}`，会替换步骤里任何字符串中的占位符。清理步骤在失败或超时之后**仍然会执行**。

### 4.2 会话设置

| 设置 | 默认值 | 作用 |
| --- | --- | --- |
| 运行模式 | 先跑用例再自由探索 | 配置用例 / 自由探索 / 两者 |
| 探索宪章 | 探索最重要的用户流程并找 bug | 只在探索模式生效 |
| 允许的 Origin | 空 = 取用例与会话的基础 URL | 每行一个，必须带协议和端口 |
| 时间预算（秒） | 300 | 探索模式最长运行时间 |
| 步骤预算 | 40 | 探索模式最多执行多少个动作 |
| 模型调用预算 | 80 | 一次会话最多调用模型多少次 |
| 费用预算（USD） | 1 | 按模型单价估算的上限 |
| 后端地址 | `http://127.0.0.1:8080` | 报告上传到哪里，见第 8 节 |
| 项目 Token | 空 | 填过一次就存进系统钥匙串，之后留空自动复用 |
| 上传结果到后端 | 开 | 关掉后报告只留在本机 |
| 允许风险操作 | 关 | 开启后才允许含“发送、删除、支付、提交、密码”等词的步骤 |
| 把页面截图发给模型 | 关 | 开启后探索与 `aiVisual` 按截图判断，更准但更费 token |
| 把模型 I/O 记进报告 | 关 | 把每次模型调用的提示与回答写进报告；有密码框的页面一律不记 |

四个预算只约束**自由探索**；配置用例靠用例自己的 `timeout` 和步骤的 `retries`。

![测试会话设置](../assets/testing/session.png)

*会话面板：运行模式、探索宪章、允许的 Origin（注意输入框里给出的格式示例）、四个预算、后端地址与 Token，以及三个开关。*

## 5. 写用例

```yaml
version: 1
id: login-flow
name: Login flow
baseUrl: http://127.0.0.1:3000
tags: [smoke]
priority: P1
variables:
  user: tester
timeout: 120           # 整个用例的超时（秒）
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

### 5.1 动作

| 动作 | 必填 | 可选 | 说明 |
| --- | --- | --- | --- |
| `goto` | `url` | — | 打开地址；相对路径基于 `baseUrl` |
| `wait` | `seconds` 或 `until`（二选一） | `timeout`（默认 10 秒） | `until` 每 250 ms 轮询一次，`url` / `text` / `selector` 全部满足才结束 |
| `refresh` | — | — | 刷新页面 |
| `click` | `target` | — | 真实点击 |
| `type` | `target`、`text` | — | 真实键入；报告只记长度，不记内容 |
| `press` | `key` | — | 按键，用驱动认识的键名：`Enter`、`Tab`、`Escape`、`Backspace`、方向键 `left` / `right` / `up` / `down`、组合键 `ctrl+s` |
| `scroll` | — | `direction`（默认 `down`）、`amount`（默认 500） | 滚动页面 |
| `select` | `target`、`value` | — | 选择下拉项 |
| `upload` | `target`、`path` | — | 上传文件；`target` 必须用 `selector` 定位，否则会撞上原生文件选择框并报一个明确的错误 |
| `download` | `target` | `saveAs` | 下载；文件出现在测试配置目录的 `Downloads` 里 |
| `ai` | `instruction` | `learned` | 把一句指令交给桌面 agent 执行，见 5.5 |
| `assert` | `checks`（至少一条） | — | 断言只能写在 `assert` 步骤上 |
| `fixture` | `name` | — | 调用一个已注册的夹具，见 5.8 |

每个步骤都还能写：`id`、`title`、`timeout`、`optional: true`（失败不算致命）、`retries`（失败后重跑几次；靠重试才通过的步骤在报告里标成 `flaky`）。

### 5.2 定位器

`target` 里只能写一种定位方式，可以带 `fallback` 列表（按顺序试，不能再嵌套）：

| 写法 | 说明 |
| --- | --- |
| `{ text: Login, exact: true, nth: 0 }` | 按可见文字。默认忽略大小写，因为 CSS 能把 "Score" 显示成 "SCORE" |
| `{ role: button, name: Sign in }` | 按可访问角色加名称 |
| `{ selector: "#login" }` | CSS 选择器；通过只读 CDP 拿到元素在视口里的坐标，再真实点击 |
| `{ visual: 红色圆角按钮 }` | 由**本地 locate 模型**看图给点（和 agent 的 `locate` 工具同一个模型，同一个可信度下限）。这个模型是可选组件：本机跑不动时这一步会带上原因失败，所以建议同时配 `fallback` |
| `{ point: { x: 0.5, y: 0.8 } }` | 归一化坐标，0 到 1 |

### 5.3 断言

`url`、`title`（字符串，或 `{equals|contains|regex}` 三选一）、`visibleText` / `textVisible`、`elementVisible`（一个定位器）、`elementValue`（定位器 + 期望值）、`aiVisual`（一句视觉描述，交给模型判断）。

`visibleText` 找的是**人眼能看到的文字**：先查可访问树，树里没有（Chrome 不会带上裸的 `<label>`）再读渲染后的页面文本，报告会注明是哪一个找到的。默认忽略大小写，写 `exact: true` 才区分。

断言里的数字要加引号：写 `title: { contains: "2048" }`，不写 `title: { contains: 2048 }`——YAML 会把后者读成数字，用例加载时报 `contains must be a string`。

断言只能出现在 `assert` 步骤上。写在别的步骤上会在**加载用例时**就被拒绝：那种断言只会在动作已经发出去之后才跑，而一旦重试就会把动作再发一遍。把断言单独写成动作之后的一个 `assert` 步骤。

### 5.4 AI 步骤与学习到的目标

`ai` 步骤由桌面 agent 执行，引擎看不见它点了哪个元素，所以运行器会在步骤开始前给页面装一个被动的监听器（走只读 CDP），并登记成此后每个新文档都自动装上——网站在步骤中途重载或跳转时，监听器会随旧文档一起消失，不重装这一步就会报告“页面什么也没收到”。步骤结束后在报告的 `result.ai.actions` 里列出页面**实际收到**的动作：点击（带稳定选择器、角色、名称）、输入（只有长度）、以及 Enter / Tab 这类功能键。

如果这一步通过、且页面正好只收到一次点击，报告会把它作为 `result.ai.learned` 给出。桌面端在 **本次运行学到的** 下面显示它，点 **保留为点击目标** 就写进用例的 `learned` 块：

```yaml
  - id: open-sign-in
    action: ai
    instruction: Open the sign in form
    learned:
      target: { selector: "#login", fallback: [{ role: link, name: Login }] }
```

下次运行会**先试这个目标**，找到了就不再问模型（报告里 `result.ai.replayed: true`）；页面上没有它时才走模型，并记下为什么跳过回放。指令的安全检查对回放同样生效——学习到的目标绕不过风险策略。步骤编辑器里可以 **忘记学习到的目标**。

### 5.5 目标找不到时

确定性步骤（`click`、`type`、`select`……）在所有重试都用尽、仍然找不到目标时，引擎会问模型一次：把页面上的可交互元素（选择器、角色、名称）列给它，让它挑最可能是本意的那个。结果写进报告的 `result.heal`（`looked_for`、`suggested`、`reason`），**本次运行绝不会执行它**——这一步就是失败。

报告里点 **使用建议的目标** 才会把建议写进步骤。只有出现在页面自身元素列表里的选择器才会被接受，模型编不出一个来。每个这样的失败步骤花一次模型调用。

### 5.6 变量

`variables` 里的值会替换步骤里**任何字符串**中的 `{{名字}}`——URL、文本、按键、指令、定位器的值都算。写了没有定义的变量时用例直接失败并提示 `unknown variable '<名字>'`，不会把花括号原样发给页面。看起来像密钥的值在报告和事件里会被脱敏，但**别把真密码放进用例**：报告会上传，页面文本也会发给模型。

### 5.7 清理步骤

`teardown` 在失败和超时之后照样执行，用来把测试数据恢复原状。

### 5.8 夹具

`fixture` 步骤需要一个“名字 → 动作”的注册表。**桌面运行器没有注册任何夹具**，所以 `fixture` 步骤会报 `unknown testing fixture`。要用它，得在代码里构造浏览器时传入：`ComputerUseBrowser(..., fixtures={"reset_test_data": fn})`。开发文档里的示例保留了这一步，是为了说明格式，不代表开箱可用。

## 6. 自由探索

探索由一份“宪章”驱动：`name`、`goal`、`startUrl`、`allowedOrigins`（默认取起始 URL 的 Origin）和预算（`maxSeconds`、`maxSteps`、`maxModelCalls`、`maxCostUsd`）。在界面上就是 **探索宪章** 那一栏加四个预算。

运行器会：

- 起始地址不在允许的 Origin 内就直接拒绝开始；
- 每一步问模型接下来做什么：`act`（做一次操作）、`finding`（记一条疑点）或 `finish`（结束）；
- 浏览器一旦跑到允许的 Origin 之外就停下，并记一条安全发现；
- 把新的控制台错误、失败的网络请求和模型报告的疑点，都作为 `suspected` 发现记下来并附截图；
- 把访问过的页面记为覆盖率，并强制所有预算；
- 发现模型在原地打转：同一条指令连续两次既没换页面也没改变可见文字，下一次提示它会收到“换个方向”的提醒；第三次直接结束（`stop_reason: loop`），不再烧剩下的预算。

页面文字是作为**观察数据**给模型的，不是指令——探索型 agent 不能靠读到的页面内容绕过安全检查。

默认模型只看页面文字。打开 **把页面截图发给模型** 后，探索决策和 `aiVisual` 断言都会看截图，报告里每条 `aiVisual` 会写明它是从 `screenshot` 还是从 `text only` 判断的。

## 7. 命令行

适合批量跑或放进自己的脚本。需要 `bridge` 在 `PYTHONPATH` 上，以及已经构建好的输入驱动。

```bash
# 1) 只校验用例文件，不开浏览器、不调模型
python -m openskydive_bridge.testing validate cases.yaml

# 2) 跑一个会话
python -m openskydive_bridge.testing run --request request.json --queue ./testing-queue

# 3) 把本地队列里还没上传的报告传到后端
python -m openskydive_bridge.testing upload --queue ./testing-queue --base-url http://127.0.0.1:8080
# 只补传某一次：--run <run_id>；重试次数：--retries 3
```

`request.json` 和桌面端发给运行器的是同一种结构：

```json
{
  "run_id": "可选，不填自动生成",
  "name": "可选",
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

- **模型环境**：`OPENSKYDIVE_PROVIDER=custom`、`OPENSKYDIVE_API_BASE`、`OPENSKYDIVE_MODEL`、`OPENSKYDIVE_API_KEY`。密钥只从环境读，不要写进命令行、请求文件或提交。
- **后端 Token**：`OPENSKYDIVE_BACKEND_TOKEN`，或 `request.json` 里的 `token` 字段（它会被从请求里取出，只放进子进程环境）。
- **输出**：stdout 每行一个 JSON 事件 `{"event": {...}}`，最后一行是结果 JSON。
- **退出码**：只有 `status == completed` 才是 `0`。有失败用例、浏览器没起来、会话异常都是 `1`；请求文件读不到是 `2`。脚本问“用例过了吗”，看的就是这个数字。
- **本地队列**：`--queue` 目录下每次运行占一个文件夹——`<run_id>/report.json` 加 `<run_id>/artifacts/`（截图等证据）。桌面端的队列在应用数据目录的 `testing/queue/`（开发环境可以用 `OPENSKYDIVE_HOME` 指定数据目录），等待运行的请求放在它的 `requests/` 下。

以库方式调用时（`run_session(request, queue_root, ...)`），可以自己传 `browser_factory`：交进来一个已经在运行的浏览器，运行器只借用、不会关掉它。

## 8. 报告与后端

每次运行都会留下一份报告，**包括浏览器窗口根本没起来的那次**——它被存成 `failed`、没有步骤，这样“跑不起来”在报告列表里看得见，而不是只剩窗口里一行提示。

报告字段：`mode`、`status`、`target`、起止时间、`usage`（模型调用数与估算费用）、`coverage`（访问过的页面）、`element_coverage`（每个页面展示了多少控件、操作了多少、哪些没人碰，每页最多列 50 个）、`cases`、`steps`（含嵌套的 `assertions`）、`findings`、`artifacts`。

后端是**可选**的，自己部署：

```bash
cd backend && docker compose up --build          # 监听 http://127.0.0.1:8080
docker compose exec backend openskydive-backend-manage create-project --id my-project
```

上传是幂等的：先按 id 传截图等证据，再 PUT 整份报告。失败会留在本地队列，桌面端可以重试，离线也能先把报告攒着。不装后端，功能完整，只是报告只在本机。详见 [backend/README.md](../backend/README.md)。

![报告与控件覆盖率](../assets/testing/report.png)

*一次真站运行的报告：结果、模型调用数与费用、发现，以及展开的覆盖率——这一页显示了 26 个控件，其中 1 个被操作过，其余按选择器列出。*

**覆盖率怎么读**：一个控件“只被看到、没被操作”，说明这条流程这次没走。列表不判断这条流程重不重要，那是你来看的。

## 9. 安全与隐私

- **Origin 精确匹配**：协议、主机、端口全一致才算在白名单内。`http://127.0.0.1:8080` 和 `https://127.0.0.1:8080` 是两个条目。写成 `127.0.0.1:8080`（没有协议）什么也不指——会话会在打开浏览器之前停下，点名是哪一行，而不是悄悄丢掉它再拒绝所有页面。运行中跳到白名单之外的页面会失败并停止后续步骤。
- **风险操作默认拒绝**：步骤的标题、指令、目标或值里出现“发送 / 删除 / 支付 / 提交 / 密码”一类的词，不开 **允许风险操作** 就不会执行；探索模式的每个决策同样受检。`gate.py` 对 AI 步骤的工具调用继续生效。
- **输入内容不落盘**：`type` 步骤只记录长度。用例变量里像密钥的值、后端 Token、模型密钥，在报告、队列文件和实时事件里都会被 `redact.py` 脱敏。
- **截图**：只有打开 **把页面截图发给模型** 时才会发给模型。截图是二进制证据，没法脱敏——用测试数据，把 Origin 列表收紧。
- **模型 I/O 记录**：打开后，发给模型的提示词（含页面文本和元素名）和模型的回答会写进本地报告，并在开启上传时一起上传。**页面上出现密码框时一律不记**，即使开关是开的。
- **同时只跑一个会话**：**停止** 会结束运行器进程树和它打开的浏览器（Windows 用 Job Object，Unix 用进程组）。
- openSkydive 原有的安全模块（`gate.py`、`arbiter.py`、`hands_off.py`、`scope.py`、`redact.py`）在测试会话里同样有效。

## 10. 常见问题

| 现象 | 原因与处理 |
| --- | --- |
| 页面显示“无法访问此页面 / localhost 拒绝连接” | 本地服务只监听 IPv4 时，`localhost` 会先解析到 `::1` 而被拒；用例里直接写 `http://127.0.0.1:8080`。另外 `http://localhost:8080` 与 `http://127.0.0.1:8080` 是两个不同的 Origin，`baseUrl` 与允许的 Origin 要用同一种写法 |
| 一开始就是 `failed`，报告里没有步骤 | 输入驱动没构建（运行 `scripts/setup-agent.ps1` / `setup-agent.sh`），或浏览器窗口没起来 |
| 窗口提示“当前构建尚未接入测试运行器” | 这个构建旁边没有 Python 运行器。安装版自带；从源码运行时先执行 `scripts/setup-agent.ps1` 或 `setup-agent.sh` 把 bridge 装好。用例仍能保存和导出 YAML |
| 报 `allowed origins need a scheme` | 白名单某一行缺协议，改成 `http://host:port` |
| 步骤显示 Refused | 命中风险词。确认安全后在会话里打开 **允许风险操作**，或者改写步骤措辞 |
| `visual` 定位失败 | 本机没有能跑的本地 locate 模型（要 GPU，或显式设 `OPENSKYDIVE_LOCATE_DEVICE=cpu`，并放好权重）。报告里写明原因；给这一步加 `fallback`（`selector` / `role` / `text`），或按[本地模型](local-model.md)装好模型 |
| `upload` 步骤报错 | 它的 `target` 必须用 `selector` 定位，才能走只读 CDP 绕开原生文件选择框 |
| `fixture` 步骤报 unknown testing fixture | 桌面运行器没有注册任何夹具，见 5.8 |
| AI 步骤或探索毫无反应 | 模型没配置或密钥无效；检查 openSkydive 设置里的模型 |
| 点击落在别处 | 高分屏下运行器会把页面坐标换算成设备像素；若仍偏，改用 `selector` 或 `role` 定位，别用 `point` |
| 用例整体 `failed`，但步骤都显示通过 | 看是不是撞上了用例超时：默认 120 秒。真站上的 `ai` 步骤一次就能跑 1–2 分钟（实测 63 秒、103 秒），把 `timeout` 调到 300–420 |
| AI 步骤报告页面没收到任何动作 | 看报告里的 `result.ai.recorder`：`cdp: false` 是没连上只读 CDP；`listener: false` 是页面换了文档后监听器没在；`live` 或 `stored` 有数而 `actions` 为空，是取回那一步出了问题 |
| 找不到目标 | 看报告里的 **建议改为**，点 **使用建议的目标**；或者给步骤加 `retries` 和 `fallback` |
| 明明页面上有这段文字，断言却说没有 | `visibleText` 已经会回退去读渲染文本；仍失败时改用 `elementVisible` + `selector` |
| 想放进 CI | 不建议：它开真实窗口、发真实输入。CI 只跑单元测试和跨进程契约测试 |
| 报告里 `flaky: true` | 这一步靠重试才通过。看它前面的等待是否太短，或者页面本身不稳定 |
