# 成员 X · AI 协作执行任务书（V2.0 拍板版 · 全程零 Docker）

> **适用对象**：成员 X 及其 AI 编程助手（可直接将本文档连同 [00_V2.0_项目设计蓝图与工程实现计划书.md](00_V2.0_项目设计蓝图与工程实现计划书.md) 一起投喂给 AI 执行）。
> **环境硬约束**：**全程 100% 零 Docker**！所有开发、测试、评测、前端展示与课堂演示全部在 **Windows + Python 3.12（`uv` / `.venv`）+ Node.js + SQLite** 下本机原生完成。
> **分工定位**：轻量动态多步调查 Agent 升级、精炼真实模型对照与消融实验、医生工作台视觉美化与演示导演栏集成、高颜值 6 板块课程作品展示网站，以及答辩 PPT、介绍视频与全队最终收口。

---

## 一、直接复制给 X 的 AI Agent 的启动提示词

```text
你是厦门大学《学科实践（三）》期末项目“临床闭环助手（ClinLoop）”中【成员 X】的专属实现 AI。
请先完整阅读本《成员 X AI 协作执行任务书（V2.0）》与同目录下的《00_V2.0_项目设计蓝图与工程实现计划书.md》。

核心工作铁律：
1. 全程零 Docker！只使用 Windows 本机 Python 3.12（优先仓库内 .venv\Scripts\python.exe，若本机默认 python 为 3.11 请使用 uv venv --python 3.12）、Node.js 与 SQLite，绝不触碰或要求运行 Docker/Compose。
2. 唯一代码起点为已克隆并通过独立复验的 ed37293（本机位置：D:\大三上电子课本+PPT\学科实践(三)\大作业项目\02_工程\ClinLoop-review-x）；请在独立开发分支（course/x-v2）上推进，推送或正式合并前须获 X 确认。
3. 严格遵守【文件写入白名单】：绝不修改 compose.demo.yml、infra/*.Dockerfile、apps/mcp_server/**、apps/api/app/routes/demo_control.py、scripts/dev.ps1（这些归成员 M）。
4. 追求“务实轻量、视觉高颜值、经得起答辩追问”：不过度工程化，不保留未完成半成品；全站统一展示名为“临床闭环助手（ClinLoop）”，正式题目为《临床任务跟踪与交接智能体》；所有实验数字必须真实可溯源，绝不拿 mock 冒充真实模型指标。
5. 按 X1 → X2 → X3 → X4 → X5 → X6 顺序逐项执行。每完成一项，必须跑通全部验收命令（保证原有 369 后端 + 43 前端测试无回归），汇报改动文件、命令与退出码，再进入下一项。
```

---

## 二、X 的文件写入权限与零冲突边界

| 权限 | 具体路径 |
| --- | --- |
| **可写白名单** | `packages/contracts/investigation.py`、`apps/worker/worker/investigator.py`、`apps/worker/worker/demo_runtime.py`（仅接入动态调查钩子）、`apps/api/app/settings.py`（仅增 `clinloop_investigation_mode` 配置）<br>`eval/**`、`tests/eval/**`、`tests/worker/test_dynamic_investigator.py`<br>`apps/web/**`（前端展示站、工作台美化、导演栏、图表与测试全部归 X）<br>`04_展示与答辩/**`、`03_实验/**`、`docs/release/contributions.md` |
| **只读红线（归 M）** | `compose.demo.yml`、`infra/**`、`apps/mcp_server/**`、`apps/worker/worker/workflow_tools.py`、`apps/api/app/routes/demo_control.py`、`scripts/dev.ps1`、`scripts/start_demo.ps1` |

---

## 三、逐项执行任务清单（X1 – X6）

### 任务 X1：实现轻量“动态多步工具调查器”（补齐真 Agent 核心灵魂）

- **目标**：在保留 `ed37293` 全部确定性安全守卫与 369 项回归测试的前提下，为结果调查环节补上一个**最小、干净、真正由决策驱动多步工具调用的调查器**，让工作台能直观展示“根据观察结果动态改变下一步工具路径”的 Agent 能力。
- **前置依赖**：无（立即可做；在 M2 合入前，若工具对象尚无 `get_scoped_orders`/`get_scoped_consults`，可用 `getattr` 优雅降级或单测内注入桩对象，M2 合入后自动生效）。
- **新建/修改文件**：
  - 新增：`packages/contracts/investigation.py`、`apps/worker/worker/investigator.py`、`tests/worker/test_dynamic_investigator.py`
  - 修改：`apps/api/app/settings.py`、`apps/worker/worker/demo_runtime.py`
- **具体实现步骤**：
  1. **定义精简调查契约（`packages/contracts/investigation.py`）**：
     - `InvestigationAction`（严格 Pydantic 模型）：`action: Literal["CALL_TOOL", "FINISH"]`，可选 `tool_name: Literal["get_labs", "get_progress_notes", "get_orders", "get_consults"]`、`reason: str`、`outcome: Literal["CONFIRMED", "NEEDS_FOLLOWUP", "GAP_CANDIDATE"] | None`、`evidence_event_ids: list[str] = Field(default_factory=list)`、`summary: str | None`；其中 `FINISH` 提交的 `evidence_event_ids` 必须全部来源于本轮真实 `ToolObservation.records` 中观察到的 `event_id`（严禁编造）。
     - `InvestigationTrace`：`steps: list[AgentStep]`、`tool_calls: list[ToolCall]`、`outcome: str`、`evidence_event_ids: list[str]`、`stop_reason: StopReason`、`model_calls: list[dict]`、`budget_used: int`。
  2. **实现动态多步循环（`apps/worker/worker/investigator.py`）**：
     - `DynamicInvestigator(tools, *, mode="scripted", provider=None, max_steps=6, timeout_seconds=30.0)`。
     - **核心循环（OBSERVE → DECIDE → ACT → RECORD）**：
       - 维护已观察工具记录列表 `observations`，每轮把“当前事项 `goal`/`item_key` + 已执行工具与简要观察 + 剩余可用只读工具”交给决策器（`scripted` 策略或真实 HTTP JSON Schema LLM）。
       - **`scripted` 动态策略**（用于 0 成本可复现演示与回归）：
         - 第 1 步调用 `get_labs` 核对结果；
         - 第 2 步调用 `get_progress_notes` 核对医生响应；
         - **分支分叉（核心亮点）**：如果 `get_progress_notes` 已找到有效医生确认 → **立刻 `FINISH(outcome="CONFIRMED")` 提前停止（仅 2 步）**；如果未找到医生确认 → **第 3 步继续追查 `get_orders`** 核对医嘱与标本采集链（若存在可查方法），收集完整上下文后再 `FINISH(outcome="NEEDS_FOLLOWUP")`（3 步）！
       - **`http` 真实模型策略**：复用与 `providers.py` 同风格的安全 HTTPS/loopback HTTP JSON Schema 调用，允许模型自主从剩余工具中选择下一步或结束；遇超时、非法工具名或超步数时记录明确错误码与 `StopReason.BUDGET_EXCEEDED` / `ToolExecutionError`，绝不伪造“未找到”。
  3. **最小侵入接入 `demo_runtime.py`**：
     - 在 `Settings` 新增 `clinloop_investigation_mode: Literal["fixed", "dynamic"] = "fixed"`（保持默认 `fixed` 令旧测试 100% 兼容）。
     - 当 `clinloop_investigation_mode == "dynamic"` 时，`_investigate_result` 委托 `DynamicInvestigator` 执行调查并将完整的多步 `AgentStep`（含每步 `REASON`/`ACT` 理由与观察摘要）写入 `AgentRun`，**后续 `Guard.apply` 状态迁移、等待更新与医生确认逻辑 100% 沿用原安全链路，模型无直接写权限**。
- **验收命令与通过标准**：
  ```powershell
  .\.venv\Scripts\python.exe -m pytest tests/worker/test_dynamic_investigator.py -q
  .\.venv\Scripts\python.exe -m pytest -q
  .\.venv\Scripts\python.exe -m ruff check .
  ```
  - 单测与演示回放必须覆盖：① **路径 B（独立正常已确认合成用例：调查开始时可见范围内已有有效医生 `PROGRESS_NOTE_CREATED` 确认）**——2 步（`get_labs` → `get_progress_notes`）提前停止、返回 `outcome="CONFIRMED"` 与真实 `evidence_event_ids` 且无误报；② **路径 A（七步主演示第 4 步：血培养阳性到达时尚无医生确认）**——动态走 3 步（`get_labs` → `get_progress_notes` → `get_orders`）核对医嘱/采集记录并返回真实 `evidence_event_ids`；③ 步数超预算触发 `BUDGET_EXCEEDED` 保留已完成轨迹；④ 非法工具名或伪造 `evidence_event_ids` 被拒绝；⑤ `fixed` 与 `dynamic` 两种模式都能通过主流程。
- **提交建议**：`feat(worker): add bounded dynamic multi-step tool investigator`

---

### 任务 X2：精炼、公平的对比与消融实验 + 导出前端图表数据（零 Docker）

- **目标**：彻底补齐“理解 LLM + 科学实证”板块，产出**100 例全量脚本回归 + 16 例真实 LLM 对比消融**两套诚实、可复现数据，并导出静态 JSON 供展示网站、PPT、视频统一引用。
- **前置依赖**：X1 完成。
- **修改/新增文件**：
  - 修改：`eval/config.py`、`eval/baselines/providers.py`、`eval/baselines/durable.py`、`eval/run_eval.py`
  - 新增：`eval/export_web_summary.py`、`tests/eval/test_v2_ablations.py`、`apps/web/src/data/evalSummary.json`
  - 归档产物：`03_实验/V2.0_正式实验报告/`（保存冻结 manifest、各组原始 JSON 与汇总表）
- **具体实现步骤**：
  1. **修复两处公平性与兼容性问题**：
     - `eval/baselines/providers.py`：允许 `HTTPModelProvider` 在 loopback（`127.0.0.1`/`localhost`）地址下接受空 `api_key`（与 Worker 保持一致），方便使用本机 Ollama / `llama-server` 或在线 API（DeepSeek / 通义千问等）。
     - `eval/baselines/durable.py`：修正 `_register_model_options`，在 HTTP 模式下除正确 `item_key` 外统一固定注入 **3 个同结构干扰项（共 4 个选项，固定确定性顺序）**（如尿培养、电解质复查、胸片复查），消除“1 选项送分”偏差。
  2. **补齐 2 个轻量消融开关（`eval/config.py` + `durable.py`）**：
     - `memory_enabled: bool = True`：设为 `False` 时，禁用跨事件持久化 `OpenLoop`/`WorkflowWaitRow` 记忆（每条事件仅凭单次局部信息处理，直观体现长程记忆缺失导致的遗漏）。
     - `tool_policy: Literal["fixed", "dynamic"] = "fixed"`：与 X1 动态调查器对齐，记录平均工具调用步数与路径分叉统计。
  3. **执行两层实验（与总蓝图完全对齐的统一矩阵）**：
     - **实验一（100 例冻结全量回归，0 成本，共 4 组）**：
       - `freeze_dataset --count 100 --seed 20260928`
       - 跑 `Rule Engine`、`ClinLoop (事件驱动 · 完整记忆)`、`ClinLoop (仅交接触发 handoff-only 消融)`、`ClinLoop (去结构化记忆 no-memory 消融)` 4 组，获取稳定大样本指标。
     - **实验二（16 例精编真实 LLM 对比与消融，共 5 组，使用 X 手头任意可用在线 API 或本机模型）**：
       - 从冻结集选取固定 **16 例**（正常 4 例 + 4 类缺口各 3 例，固定病例 ID 与 4 选项顺序），真实跑通 **`Direct LLM`、`RAG + Template`、`ClinLoop (fixed)`、`ClinLoop (dynamic)`、`ClinLoop (no-memory)`** 5 组；若某病例模型返回 schema 失败，**如实计入失败率与失败案例库，绝不隐藏**。
       - *备选保底*：若执行 X2 时暂未配置真实 API Key，先完成全部代码、单测与 100 例 4 组全量导出，并在 `evalSummary.json` 中将 16 例真实模型 5 组显式标记 `status: "pending_api_run"`，待配置好 Key 后一键重跑更新 JSON 即可！
  4. **导出网站专用数据（`eval/export_web_summary.py`）**：
     - 将上述冻结报告汇总为精简、干净的 `apps/web/src/data/evalSummary.json`（含 `dataset_sha256`、`model_name`、100 例 4 组与 16 例 5 组各方法 Recall / Precision / F1 / False Alarm Rate / Evidence Coverage / Handoff Omission Rate / 平均工具步数 / Token 与时延 / 失败计数 / 2 个典型失败与边界案例）。
- **验收命令与通过标准**：
  ```powershell
  .\.venv\Scripts\python.exe -m pytest tests/eval -q
  .\.venv\Scripts\python.exe -m eval.freeze_dataset --count 100 --seed 20260928 --output 03_实验/V2.0_正式实验报告/manifest-100.json
  # 执行 100 例 4 组实跑与 16 例 5 组导出后，校验实际产物与 evalSummary.json 字段完整：
  .\.venv\Scripts\python.exe -m eval.export_web_summary --input-dir 03_实验/V2.0_正式实验报告 --output apps/web/src/data/evalSummary.json
  ```
  - 全部评测单测通过；`03_实验/V2.0_正式实验报告/` 下各组原始实跑 JSON 齐全；`apps/web/src/data/evalSummary.json` 实际生成、合法可读、无缺失字段且不含任何 API 密钥或原始隐私文本。
- **提交建议**：`feat(eval): add fair multi-option eval, ablation switches, and showcase data export`

---

### 任务 X3：医生工作台视觉全面美化 + 接入“演示导演控制栏”与动态轨迹视图

- **目标**：把当前偏素朴的工程页面升级为**课堂汇报一眼惊艳的现代医疗 SaaS 风格交互 Demo**，让评委在浏览器里直观看到“双患者异步恢复 + 动态多步工具取证 + 医生审核与交接封存”的全过程。
- **前置依赖**：M2 已冻结契约（即使 M2 尚未合入，X3 也可先按契约二写好前端客户端与 Mock 测试，M2 合入后即刻实连）。
- **修改/新增文件**：
  - 修改：`apps/web/src/workspace.css`、`apps/web/src/App.tsx`、`apps/web/src/api/types.ts`、`apps/web/src/api/client.ts`、`apps/web/src/components/DemoWorklist.tsx`、`apps/web/src/components/AgentTracePanel.tsx`、`apps/web/src/components/EvidenceDrawer.tsx`、`apps/web/src/components/HandoffDraftPanel.tsx`
  - 新增：`apps/web/src/components/DemoDirectorBar.tsx`、`apps/web/src/components/DemoDirectorBar.test.tsx`
- **具体视觉与交互升级要求**：
  1. **全站统一命名与视觉体系**：
     - 标题统一为 **临床闭环助手 · ClinLoop**，副标题标注“临床任务跟踪与交接智能体｜合成病例工程演示”。
     - 升级 `workspace.css` 视觉设计：清爽浅灰画布（`#f6f8fb`）+ 纯白微阴影卡片 + 医疗青蓝主色（`#0f766e` / `#0369a1`）+ 语义状态徽章（等待中-琥珀、待继续-天蓝、需审核-珊瑚红、已确认/已封存-翠绿），统一圆角、间距、字体层级与响应式布局，**严禁花哨廉价渐变或文字溢出**。
  2. **新增「演示导演控制栏（`DemoDirectorBar`）」**：
     - 置于工作台顶部可折叠横条，严格按 `docs/development/m-v2-handoff.md` 对接 M2 的 `GET /api/v1/demo/scenario/state`、`POST /api/v1/demo/scenario/step`、`POST /api/v1/demo/scenario/reset`。
     - 展示 7 步横向进度节点（1/7 → 7/7）、当前步骤临床解说文案、主按钮 **「推进下一步 ▶」** 与次按钮 **「重置演示 ↺」**。
     - **异步轮询与异常交互规范**：调用 `POST /step` 期间按钮置灰防连点；收到响应后按 400ms–500ms 轮询 `GET /state`（必要时结合 `/events/{event_id}/processing`）直至本步变为 `DONE`（代表 Worker 已处理完成），再刷新待继续列表与时间线；轮询超过 15 秒显示超时重试提示，作业 `FAILED` 时展示明确 `last_error` 错误条、不静默跳过；第 4 步展示 `duplicate_check_status: 409` 防重标识，第 7 步提供快速跳转草稿 `handoff_id`。
     - 当后端未提供该端点或处于非演示模式（404）时自动隐藏，不破坏原有单测与工作台使用。
  3. **美化「动态 Agent 取证轨迹面板（`AgentTracePanel`）」**：
     - 把原本单调的文字列表升级为**可视化步骤时间轴**：清晰标出每一步是 `REASON` 还是 `ACT`、调用了哪个 MCP 工具、返回的记录数/引用 ID、最终停止原因（`SUFFICIENT_EVIDENCE` / `WAITING_EXTERNAL_EVENT` / `REQUIRES_CLINICIAN_REVIEW`）、运行模式标签（`动态多步 Agent` / `脚本化决策` / 真实模型名 + Token/耗时），并高亮父子 `resumed_from_run_id` 恢复链路。
- **验收命令与通过标准**：
  ```powershell
  npm.cmd --prefix apps/web run lint
  npm.cmd --prefix apps/web run format:check -- --end-of-line auto
  npm.cmd --prefix apps/web run test -- --run
  npm.cmd --prefix apps/web run build
  ```
  - 43 项原有 Vitest 全部通过 + 新增 `DemoDirectorBar` 测试通过，`tsc` 与 `vite build` 退出码 `0`。
- **提交建议**：`feat(web): polish clinical workbench UI, add demo director stepper and dynamic trace timeline`

---

### 任务 X4：打造高颜值 6 板块“课程作品展示网站”（直接对应 25% 成绩）

- **目标**：把现有的单页 `ProjectOverview.tsx` 扩展为一个完整、专业、图文并茂的**课程项目作品展示网站**，并设为默认首屏入口（或顶部 Tab 零刷新一键在展示站与实时工作台之间切换）。
- **前置依赖**：X2（`evalSummary.json`）与 X3（视觉体系）；M3 完成后填入 M 的 MCP 宿主截图与 JSON 摘要。
- **修改/新增文件**：
  - 修改：`apps/web/src/components/ProjectOverview.tsx`、`apps/web/src/App.tsx`
  - 新增：`apps/web/src/components/showcase/` 下模块化组件：
    - `HeroOverview.tsx`（项目痛点、核心价值主张、核心指标亮点卡片、一键进入交互 Demo 按钮）
    - `ArchitectureSection.tsx`（原 ClinLoop 基线 vs 课程 V2.0 二次开发演进对照表 + 清晰 SVG/结构化系统架构图 + Deterministic Guard 四道安全边界）
    - `DynamicAgentShowcase.tsx`（并排对比“正常已确认 2 步提前停止” vs “未响应 3 步追查医嘱”两条真实动态工具路径）
    - `EvalDashboard.tsx`（消费 `evalSummary.json`，用干净的轻量 SVG 柱状图/对比表展示 100 例全量回归 + 16 例真实 LLM 对照与消融 + 失败案例分析，清晰注明样本量、模型与合成数据边界）
    - `McpExtensionSection.tsx`（展示 8 个只读 MCP 工具矩阵、开源宿主 `.mcp.json` 片段、与 M3 提供的宿主实跑截图）
    - `TeamSection.tsx`（M 与 X 清晰分工矩阵、AI 协同开发流程说明、Windows 零 Docker 3 条命令复现指引）
  - 新增静态素材目录：`apps/web/public/showcase/`（放入 M3 的 MCP 宿主截图）
- **验收命令与通过标准**：
  ```powershell
  npm.cmd --prefix apps/web run lint
  npm.cmd --prefix apps/web run format:check -- --end-of-line auto
  npm.cmd --prefix apps/web run test -- --run
  npm.cmd --prefix apps/web run build
  ```
  - 启动本地服务浏览 `http://127.0.0.1:5173/?view=overview`，6 个板块在 1440px 与 1280px 常见答辩投影分辨率下排版美观、无折行错位、无假数字、点击“进入交互工作台”直接畅通。
- **提交建议**：`feat(web): build complete 6-section course showcase website with real eval charts`

---

### 任务 X5：双人候选联调、配合 M5 交叉复核与正式冻结

- **目标**：将 M 的 `course/m-v2` 与 X 的 `course/x-v2` 合入 `course/v2-final` 形成**候选提交**，完成本地零 Docker 彩排后交由 M5 独立交叉复核；复核发现问题修复复验后再**正式冻结最终 commit**。
- **前置依赖**：M1–M4 与 X1–X4 全部完成。
- **具体步骤（严格按序：候选联调 → M5 复核 → 修复复验 → 正式冻结）**：
  1. 合并两方分支至 `course/v2-final` 形成候选提交（因严格遵守白名单，几乎零冲突）。
  2. 将 M3 产出的宿主截图（`inspector-tools.png`、`inspector-blood-culture.png`）复制到 `apps/web/public/showcase/` 并在展示站确认加载清晰。
  3. 在 X 的 Windows 机器上（全程零 Docker）执行候选联调终检：
     ```powershell
     .\.venv\Scripts\python.exe -m scripts.verify_release
     .\scripts\start_demo.ps1 -Fresh -WithMcp -InvestigationMode dynamic
     ```
  4. 在浏览器完整走通：展示站 6 板块 → 切工作台 → 用导演控制栏 1/7 到 7/7 跑通双患者交错恢复 → 查看原始证据与动态工具轨迹 → 人工点击封存交接 → 点击重置再跑一遍确认稳如泰山。
  5. 将候选提交号交给 M 执行 **M5 独立交叉复核**；若 M5 发现缺陷，先修复并重跑 `verify_release` 复验，全部签认通过后再**正式冻结最终发布 commit hash**，作为 X6 与 M6 的唯一基线。

---

### 任务 X6：基于冻结提交产出答辩 PPT、5–6 分钟演示视频与最终团队分工文档（直接对应 15% 成绩）

- **目标**：在 X5+M5 正式冻结最终 commit 后，一次性交付全部答辩材料，存入 `04_展示与答辩/`。
- **前置依赖**：X5 候选联调通过 + M5 交叉复核签字 + 最终 commit 正式冻结。
- **输出产物**：
  1. **`docs/release/contributions.md`**：简明客观记录原 ClinLoop 基线来源 + 本学期 M 与 X 各自负责的模块、关键提交号与 AI 协同开发方式（交 M 审校签认）。
  2. **`04_展示与答辩/临床闭环助手_答辩PPT大纲与讲稿.md` 及最终 PPT（12–14 页）**：
     - P1 封面（项目名、题目、成员 M/X）
     - P2 临床痛点：为什么住院查房的跨小时跟进容易断链？
     - P3 项目定位与课程对齐（Agent 二次开发 + MCP 开源扩展 + 模拟边界声明）
     - P4 系统总体架构（事件驱动 + 持久化 Worker + MCP + Guard + 工作台）
     - P5 二次开发演进：从旧基线 `2795b56` 到 V2.0 的关键升级
     - P6 核心机制一：异步挂起/恢复与跨患者隔离（双患者 + 错标本 + 药敏依赖）
     - P7 核心机制二：轻量动态多步工具调查（展示 2 步提前停止 vs 3 步追查医嘱对比）
     - P8 核心机制三：Deterministic Guard 安全守卫与医生在环审核封存
     - P9 开源宿主 MCP 扩展实证（8 个只读工具 + 宿主实跑截图，直击课件第 5 页）
     - P10 实验设计与结果：100 例全量机制回归 + 16 例真实 LLM 对照与消融图表
     - P11 失败案例与局限性分析（诚实分析模型耗时/错误与模拟数据边界）
     - P12 现场/视频 Demo 展示（演示导演栏实操）
     - P13 团队分工（M/X 明确边界与 AI 协同实践）+ Q&A
  3. **`04_展示与答辩/临床闭环助手_项目介绍视频.mp4`（5–6 分钟，1080p）**：
     - 0:00–0:45 痛点引入 + 展示站总览浏览；
     - 0:45–3:15 核心 Demo 实时录屏（通过导演栏演示双患者查房 → B 先到 → A 错标本隔离 → A 血培养到达与重复 409 → 医生确认建药敏等待 → 药敏二次恢复 + 动态工具轨迹 → 核对并封存交接）；
     - 3:15–4:15 展示开源宿主加载 MCP 工具查证环节（若 M 提供可选短录屏则直接剪入；否则使用 M3 必交的高清 MCP Inspector 截图 + `verify_host_mcp.py` 实跑终端输出画面）；
     - 4:15–5:15 展示对比/消融实验图表、失败案例与团队分工收尾。
- **最终提交前核对**：确认源码仓库（冻结 commit）、展示网站构建产物、PPT、视频、分工说明 5 项齐全，数字与版本 100% 对齐。
