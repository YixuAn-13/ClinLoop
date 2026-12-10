# 成员 M · AI 协作执行任务书（V2.0 拍板版）

> **适用对象**：成员 M 及其 AI 编程助手（可直接将本文档连同 [00_V2.0_项目设计蓝图与工程实现计划书.md](00_V2.0_项目设计蓝图与工程实现计划书.md) 一起投喂给 AI 执行）。
> **分工定位**：底座加固、只读工具扩展、演示导演后端接口、开源宿主 MCP 可加载扩展包、一键演示脚本、（可选）PG/容器复验，以及对 X 侧产物的独立交叉复核。
> **核心减负声明**：**无需重写 Redis Streams 通知、租约续期或旧 Worker 写防护**；Docker Compose 若本机环境受阻**不阻塞**课程交付。把精力集中在 6 个高性价比、直接服务答辩演示与课程评分的任务上。

---

## 一、直接复制给 M 的 AI Agent 的启动提示词

```text
你是厦门大学《学科实践（三）》期末项目“临床闭环助手（ClinLoop）”中【成员 M】的专属实现 AI。
请先完整阅读本《成员 M AI 协作执行任务书（V2.0）》与同目录下的《00_V2.0_项目设计蓝图与工程实现计划书.md》。

核心工作铁律：
1. 唯一代码起点为 course/m-demo @ ed3729337eaac50a4141eb57e8e5ab1cda303ee3；所有改动必须在独立分支（如 course/m-v2）上推进，严禁直接修改未授权分支或推送远端（推送/合并需 M 明确确认）。
2. 严格遵守【文件写入白名单】：绝不修改 apps/web/**、apps/worker/worker/investigator.py、packages/contracts/investigation.py、eval/**、04_展示与答辩/**（这些归成员 X）。
3. 严禁过度工程化：不做 Redis Streams 队列重写、租约续期或旧 Worker 写防护；所有改动保持小步、可测试、全绿回归（ruff + pytest 必须退出 0）。
4. 按 M1 → M2 → M3 → M4 → M5 → M6 顺序逐项执行。每完成一项，必须先跑通该项列出的全部验收命令，输出“改动文件清单 + 实跑命令与退出码 + 交接给 X 的具体信息”，再进入下一项。
```

---

## 二、M 的文件写入权限与零冲突边界

| 权限 | 具体路径 |
| --- | --- |
| **可写白名单** | `scripts/dev.ps1`、`scripts/start_demo.ps1`、`scripts/run_demo.py`<br>`apps/mcp_server/**`、`apps/worker/worker/workflow_tools.py`、`apps/worker/worker/mcp_client.py`<br>`apps/api/app/routes/demo_control.py`、`apps/api/app/main.py`（仅注册新路由）、`apps/api/openapi.json`<br>`extensions/mcp-host-kit/**`<br>`compose.demo.yml`、`docs/development/**`、`tests/mcp/**`、`tests/api/test_demo_control.py` |
| **只读红线（归 X）** | `apps/web/**`、`packages/contracts/investigation.py`、`apps/worker/worker/investigator.py`、`apps/worker/worker/demo_runtime.py`、`eval/**`、`04_展示与答辩/**` |

---

## 三、逐项执行任务清单（M1 – M6）

### 任务 M1：对齐团队集成分支 + 修复本地启动脚本 `dev.ps1`

- **目标**：以 `ed37293` 切出清晰工作分支，并修复 X 侧独立复验发现的两个 `dev.ps1` 小缺口（默认 PATH 可能是 Python 3.11；`install` 未安装 `dev` 测试工具组）。
- **前置依赖**：无（立即可做）。
- **修改文件**：`scripts/dev.ps1`
- **具体实现步骤**：
  1. 从 `ed37293` 创建本地分支 `course/v2-final`（基准）及 M 的开发分支 `course/m-v2`。
  2. 在 `scripts/dev.ps1` 中：
     - 新增可选开关参数 `[switch] $Dev`（或在 `install` 时默认通过 `pip install -e . --group dev` / 检查 pip 版本，若支持则装 dev 依赖，使 `pytest`、`ruff`、`pytest-asyncio` 随 `install` 一步就位）。
     - 在创建 `.venv` 前校验目标 Python 版本是否 `>= 3.12`；若默认 `python` 低于 3.12（例如 Windows 上装了 MSYS2 Python 3.11），优先自动探测 `python3.12` / `py -3.12`，仍未找到则给出清晰报错提示（指导传 `-Python <path>` 或用 `uv venv --python 3.12`）。
- **验收命令与通过标准**：
  ```powershell
  .\scripts\dev.ps1 install -Dev
  .\.venv\Scripts\python.exe --version          # 必须 >= 3.12
  .\.venv\Scripts\python.exe -m ruff check .    # 退出码 0
  .\.venv\Scripts\python.exe -m pytest -q       # 369 passed, 3 skipped, 退出码 0
  ```
- **提交建议**：`chore(dev): enforce Python 3.12 check and dev dependency install in dev.ps1`
- **交接给 X**：确认 `course/v2-final` 起点为 `ed37293`，通知 X 可拉取最新 `scripts/dev.ps1`。

---

### 任务 M2：扩展只读作用域工具接口 + 实现“演示导演控制栏”后端 API

- **目标**：一次交付 X 侧所需的两个后端契约——① 给动态调查器提供 `get_scoped_orders` 与 `get_scoped_consults`；② 给前端提供课堂答辩“一键推进 1/7→7/7 + 一键重置”的真实后端控制接口。
- **前置依赖**：M1 完成。
- **修改/新增文件**：
  - 修改：`apps/mcp_server/mcp_server/adapters.py`、`apps/worker/worker/workflow_tools.py`、`apps/api/app/main.py`、`apps/api/openapi.json`
  - 新增：`apps/api/app/routes/demo_control.py`、`tests/api/test_demo_control.py`
  - 扩充：`tests/mcp/test_scoped_tools.py`
- **具体实现步骤**：
  1. **只读作用域工具扩展（契约一）**：
     - 在 `RepositoryTools`（`adapters.py`）和 `NetworkWorkflowTools`（`workflow_tools.py`）上新增两个方法，签名与 `get_scoped_labs` 保持完全一致，返回 `ToolObservation`：
       - `get_scoped_orders(self, scope: InvestigationScope) -> ToolObservation`（独立 MCP 模式下调 `get_orders`，并校验返回事件均为 `ORDER_UPDATED` 且与事件库一致）
       - `get_scoped_consults(self, scope: InvestigationScope) -> ToolObservation`（独立 MCP 模式下调 `get_consults`，并校验返回事件均为 `CONSULT_NOTE_CREATED` 且与事件库一致）
     - 在 `tests/mcp/test_scoped_tools.py` 中补充 `get_scoped_orders` 和 `get_scoped_consults` 的作用域隔离（跨患者/跨就诊/未来时间不可见）与进程内/MCP 一致性测试。
  2. **演示导演控制栏 API（契约二）**：
     - 新建 `apps/api/app/routes/demo_control.py`，挂载在 `/api/v1/demo/scenario` 下，所有接口先调用 `_require_demo()`（`DEMO_RUNTIME_ENABLED=true` 才生效，否则 404）。
     - 实现 3 个端点：
       - `GET /api/v1/demo/scenario/state`：根据数据库中已存在的演示事件 ID（复用 `packages/fixtures/live.py` 的 `demo_events` 与 `demo_order_events`）与交接草稿，实时计算 7 个步骤各自状态（`PENDING` / `DONE`）与 `current_step`（0–7）。
       - `POST /api/v1/demo/scenario/step`：接收可选 `{"step": int | null}`（默认执行 `current_step + 1`）。内部调用与 `POST /api/v1/events` **完全相同的事件校验、入库与 `enqueue_event` 事务逻辑**（第 5 步自动查找当前 `P-1001` 血培养 `loop_id` 并提交 `EVT-1003`；第 7 步调用真实 `create_draft`）。若该步事件已存在（例如用户在页面手动点击了确认），幂等跳过而非报 500；第 4 步可返回 `duplicate_check_status: 409` 字段供前端展示“重复事件拦截成功”。
       - `POST /api/v1/demo/scenario/reset`：安全门禁——仅允许当 `DATABASE_URL` 为 SQLite 且数据库文件名以 `demo` 或 `review` 开头时执行；清空业务事件/任务/证据/运行/交接/审计表后重新调用 `seed_live_case(session)`，返回重置后的 `state`。非演示库拒绝并返回 `403`。
     - 重新导出 `apps/api/openapi.json`。
- **验收命令与通过标准**：
  ```powershell
  .\.venv\Scripts\python.exe -m pytest tests/mcp/test_scoped_tools.py tests/api/test_demo_control.py -q
  .\.venv\Scripts\python.exe -m ruff check .
  .\.venv\Scripts\python.exe -m ruff format --check .
  ```
  - 要求：`test_demo_control.py` 完整覆盖 7 步推进、重复步幂等、非 demo 库拒绝 reset（403）、demo 关闭时返回 404；全套 `pytest` 无回归。
- **提交建议**：`feat(api,mcp): add scoped order/consult tools and demo scenario stepper endpoints`
- **交接给 X**：将本提交号、`demo_control.py` 实际响应样例 JSON 发给 X，供 X 接入动态调查器与前端导演栏。

---

### 任务 M3：产出“开源 Agent 宿主 MCP 可加载扩展包”与实跑证据（课程核心合规项）

- **目标**：直接对应课程 PPT 第 5 页“为开源 Agent 环境开发插件”和第 8 页“Agent 系统研究与二次开发”，零废话、零重写，直接复用项目已验收的 8 个官方 MCP 只读工具，打包成一个**真正能被外部开源 Agent 宿主加载运行的轻量扩展包**。
- **前置依赖**：M2 完成（可与 X2/X3 并行）。
- **新增文件**：
  - `extensions/mcp-host-kit/README.md`（安装与加载说明，明确区分“外部只读临床工具扩展”与“主系统 Worker”）
  - `extensions/mcp-host-kit/.mcp.json`（标准 MCP Streamable HTTP 客户端配置，指向 `http://127.0.0.1:8001/mcp`）
  - `extensions/mcp-host-kit/SKILL.md`（供 Claude Code / Codex 等开源宿主读取的临床闭环调查指令集：定义如何按患者/就诊/时间边界调用 `get_labs`、`get_orders`、`get_progress_notes`、`get_consults` 进行只读取证，并严守“不诊断、不开医嘱、必须附带原始 `event_id`”安全边界）
  - `extensions/mcp-host-kit/verify_host_mcp.py`（独立最小验证脚本：使用官方 `mcp` Python SDK 模拟外部宿主连接 `/mcp`，列出 8 工具并对已运行的合成病例 `P-1001` 执行 `get_patient_snapshot` + `get_labs` + `get_orders` + `get_progress_notes`，输出结构化 JSON 证据）
  - `extensions/mcp-host-kit/evidence/`（存放实跑截图 1–2 张：如在 Claude Code / Codex / MCP Inspector 中加载 `ClinLoop Read Tools` 并成功查询合成患者 `P-1001` 的截图 + `verify_host_mcp.json`）
- **具体实现步骤**：
  1. 启动本地演示数据库（运行完前 4 步使其包含 `P-1001` 的计划、医嘱与血培养结果）和 `.\scripts\dev.ps1 mcp`。
  2. 编写上述配置、`SKILL.md` 和 `verify_host_mcp.py`，运行并保存 `verify_host_mcp.json`。
  3. 用你本机任意一个开源 Agent 宿主（优先 Claude Code / Codex CLI / 官方 MCP Inspector）挂载 `.mcp.json`，提问或查询合成患者 `P-1001`（就诊 `ENC-2001`）当前血培养是否已有结果和医生确认，**截 1–2 张清晰截图（必交基线）**存入 `extensions/mcp-host-kit/evidence/`。另 20–30 秒宿主短录屏为**可选加分项（非阻塞）**——如方便录制可提供给 X6 剪入视频，否则 X6 直接使用必交的高清截图与 `verify_host_mcp.py` 终端输出画面。
- **验收命令与通过标准**：
  ```powershell
  .\.venv\Scripts\python.exe extensions/mcp-host-kit/verify_host_mcp.py --endpoint http://127.0.0.1:8001/mcp --output extensions/mcp-host-kit/evidence/verify_host_mcp.json
  ```
  - 退出码 `0`，输出包含 8 个只读工具名及真实查询到的 `P-1001` 源记录；目录内有可读截图。
- **提交建议**：`feat(mcp): package loadable MCP host extension kit and verification evidence`
- **交接给 X**：把 `extensions/mcp-host-kit/evidence/` 的截图、JSON 摘要及 `.mcp.json` 片段交给 X，用于填充展示网站的“MCP 开源宿主扩展”板块与 PPT。

---

### 任务 M4：编写课堂答辩“一键启动演示脚本” `scripts/start_demo.ps1`

- **目标**：消除课堂答辩时手动开 4 个终端、敲一堆参数的翻车风险，让 M 或 X 在 Windows 上**一条命令**拉起完整本地演示（新建干净演示库 → 启动独立 MCP → 启动 API → 启动 Worker → 启动 Web 并自动提示打开展示站首页）。
- **前置依赖**：M1–M2 完成。
- **新增文件**：`scripts/start_demo.ps1`
- **具体实现步骤**：
  1. 支持参数：
     - `-Mode scripted|http`（默认 `scripted`）
     - `-InvestigationMode fixed|dynamic`（默认 `dynamic`，透传给 `CLINLOOP_INVESTIGATION_MODE`）
     - `-WithMcp`（默认开启，拉起独立 MCP 服务 `127.0.0.1:8001/mcp`）
     - `-Fresh`（默认开启，创建/重置 `artifacts/demo-live.sqlite3` 并执行 `seed`）
     - `-ApiPort 8000`、`-WebPort 5173`、`-McpPort 8001`
  2. 脚本依次：校验 `.venv` 与 `apps/web/node_modules` 存在 → 执行迁移与种子 → 拉起 MCP/API/Worker/Web 子进程并等待 `/healthz` 就绪 → 清晰打印展示网站入口 `http://127.0.0.1:5173/?view=overview` 与工作台入口 `http://127.0.0.1:5173/?patient=P-1001` → 捕获 `Ctrl+C` 退出时自动清理全部子进程（不留孤儿进程）。
- **验收命令与通过标准**：
  - 在 Windows PowerShell 中执行 `.\scripts\start_demo.ps1`，确认所有服务在 15 秒内就绪、浏览器可访问、按 `Ctrl+C` 后所有 uvicorn/worker/vite 子进程干净退出。
- **提交建议**：`feat(scripts): add one-command local classroom demo launcher`

---

### 任务 M5：（可选加分）基础设施复验 + 对 X 侧 V2.0 分支的独立交叉复核

- **目标**：不阻塞主线的前提下，按需补齐 PG/Compose 证据，并**必做**对 X 侧合入代码的交叉复核（体现真实两人协同质量保障）。
- **前置依赖**：X 完成 X1–X4 并发起合入请求。
- **具体步骤**：
  1. **必做（在冻结前对候选提交交叉复核）**：拉取包含 X1–X4 的 `course/v2-final` 候选提交（注意：冻结发生在 M5 复核通过并完成必要修复之后），在 M 本机使用 `.\scripts\start_demo.ps1` 亲测：
     - 展示网站 6 个板块渲染正常、无控制台报错、数字与 `evalSummary.json` 一致；
     - 演示导演栏从 1/7 推进到 7/7、人工核对封存、再点击“重置演示”重新跑一遍均丝滑通过；
     - 完整跑通 `.\.venv\Scripts\python.exe -m scripts.verify_release`，退出码 `0`。
  2. **可选（不阻塞）**：若本机 Docker Desktop 恢复正常，按 `docs/development/full-environment.md` 实跑一次 `compose.demo.yml` 并记录命令输出；若仍受阻，直接沿用已有的独立 PostgreSQL 16.16 实跑记录，**切勿死磕 Docker 耽误答辩**。
- **交接产出**：输出一份简短的《M 侧 V2.0 交叉复核记录》（提交号、实测命令、退出码、发现的问题或签字通过）。

---

### 任务 M6：分工签认与答辩物料审校

- **目标**：与 X 对齐最终代码冻结提交、个人贡献描述与架构/MCP 讲解页。
- **具体步骤**：
  1. 审校 X 整理的 `docs/release/contributions.md` 中 M 的模块归属（底座持久化与作业队列、跨患者工作台原版与 API、独立 MCP 服务与开源宿主扩展包、演示导演后端与一键启动脚本、PG 16.16 与交叉复核）。
  2. 审校答辩 PPT 中的“系统架构、MCP 工具与安全守卫、工程测试与复现”页面，准备答辩现场的 2 分钟技术讲解口径。
