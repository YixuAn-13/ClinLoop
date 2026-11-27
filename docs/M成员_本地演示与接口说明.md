# 循程：M 成员本地演示与接口说明

这份说明对应 `course/m-demo` 工作目录。它在原项目基础上接通了两名合成患者的事件接入、等待与恢复、结果来源追踪和交接草稿。项目运行的核心是：医生提出计划后，系统把尚未满足的条件保存下来；另一项检查完成时，只恢复与该患者、就诊和检查相匹配的事项，再把原计划和新结果交还给医生。

## 当前能演示什么

1. 两名患者分别产生查房计划，系统保存原话、负责人、就诊和等待的检查。
2. 患者 B 的结果先到，医生的跨患者待继续列表出现 B；A 继续等待。A 的另一标本结果到达时，不会唤醒 A 的计划。
3. A 的血培养结果到达后，A 和 B 都在列表中。重复提交同一事件会返回 `409`，不会增加第二条记录。
4. 模拟医生确认 A 的结果，系统记录这次响应，并建立同一标本的药敏等待。药敏结果到达后，A 再次进入列表，可以查到原计划、结果来源、证据和两次运行之间的关联。
5. 生成 A 的交接草稿，草稿包含尚需跟进的事项和对应来源。逐步演示允许操作者核对后执行封存；自动演示保留草稿。

演示使用脚本化决策：示例事件已经提供结构化的 `item_key` 和目标，当前代码不会从任意自然语言自主提取意图，也没有调用真实大模型。后台处理、数据库、查询工具、来源回跳和交接接口是实际执行的；`mode=scripted` 用来标识决策方式。

## 启动环境

需要 Windows、PowerShell、Python 3.12 或以上，以及 Node.js 22 或以上。以下命令均在 `ClinLoop-M` 目录执行。第一次运行时安装依赖：

```powershell
.\scripts\dev.ps1 install
```

选择本轮新的 SQLite 文件，执行迁移并注册两名合成患者和各自就诊：

```powershell
.\scripts\dev.ps1 seed -DatabasePath 'artifacts/demo-01.sqlite3'
```

同一数据库重复执行 `seed` 不会重复增加患者，也不会清除已经提交的事件。每轮完整演示应更换文件名，例如 `demo-02.sqlite3`；演示脚本不会自动删除或重置现有数据。

分别打开两个 PowerShell 窗口，进入 `ClinLoop-M` 后启动 API 和 Worker。两个命令必须使用同一个数据库路径：

```powershell
.\scripts\dev.ps1 api -DatabasePath 'artifacts/demo-01.sqlite3'
```

```powershell
.\scripts\dev.ps1 worker -DatabasePath 'artifacts/demo-01.sqlite3'
```

API 默认地址为 `http://127.0.0.1:8000`。如果还需要查看原有医生工作台，在第三个窗口运行：

```powershell
.\scripts\dev.ps1 web
```

原工作台默认地址为 `http://127.0.0.1:5173/?patient=P-1001`。现有页面能继续查看原有患者工作台功能；跨患者「待我继续」区域和对应医生操作按钮尚未接入页面，目前通过下面的演示脚本和接口查看。完成使用后，在各自的窗口按 `Ctrl+C` 关闭进程。

## 按步骤运行

在另一个窗口进入 `ClinLoop-M`，运行：

```powershell
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -m scripts.run_demo
```

每步按一次回车。脚本会通过真实 API 提交事件，等待 Worker 处理完成，再读取待继续列表并检查结果。演示输出包含事件 ID、患者、事项、证据和运行 ID。生成交接草稿后，操作者可核对内容及证据；只有明确输入 `yes` 才会执行模拟封存。

联调时可以自动推进七步：

```powershell
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -m scripts.run_demo --auto
```

`--auto` 不执行交接封存。换端口时，API 和脚本分别指定相同端口，例如 `dev.ps1 api ... -ApiPort 18529`，脚本加 `--base-url http://127.0.0.1:18529`。如同时启动 Web，也要给 `dev.ps1 web` 指定同一个 `-ApiPort`。

验证中断恢复时，可在第 5 步后、发布药敏结果前关闭 Worker，按回车提交药敏事件，再用原数据库路径重新启动 Worker。需要给停机操作留时间时，演示脚本可加 `--timeout 60`。事件在 Worker 停止时保持 `PENDING`，重启后应变为 `DONE` 并出现在待继续列表。

## 已有接口与联调约定

以下路径以 `/api/v1` 为前缀；本地交互式说明可访问 `http://127.0.0.1:8000/docs`。身份头是本地演示约定，并非真实的身份认证。

| 需要的内容 | 接口 | 说明 |
| --- | --- | --- |
| 提交计划、结果或医生响应 | `POST /events` | 新事件返回 `202`，重复事件 ID 返回 `409`；事件与待处理作业一起保存。请求头身份需与事件中的医生或检验系统身份相符。 |
| 查看处理状态 | `GET /events/{event_id}/processing` | 返回 `PENDING`、`DONE` 或 `FAILED`，以及尝试次数、错误码、诊断信息 `diagnostic` 和 `mode`。`DONE` 表示作业执行完毕，界面仍需检查诊断并重新读取事项状态。 |
| 查看跨患者待继续事项 | `GET /worklist` | 请求头使用 `X-Actor-Id: DR-001`、`X-Actor-Role: PHYSICIAN`。只返回该医生当前 `RESULT_AVAILABLE` 的事项。 |
| 查看原计划和事项证据 | `GET /loops/{loop_id}` | 返回事项、意图原文和证据摘要。 |
| 回看原始证据 | `GET /evidence/{evidence_id}/source` | 返回证据对应的原始事件，包括患者、就诊、来源和内容。 |
| 查看恢复轨迹 | `GET /loops/{loop_id}/trace` | 返回触发事件、工具调用、结果引用及 `resumed_from_run_id`。 |
| 生成、读取和封存交接 | `POST /patients/{patient_id}/handoff/draft?encounter_id=...`、`GET /handoff/{handoff_id}`、`POST /handoff/{handoff_id}/seal` | 草稿按就诊读取事项和证据；医生确认封存仍使用原有审核规则。 |

`worklist` 每项包含 `patient_id`、`encounter_id`、`loop_id`、`intent_id`、`plan_event_id`、`result_event_id`、`result_evidence_id`、`goal` 和 `ready_at`。列表的去重依据是具体事项和结果；不能仅凭患者或检查大类合并。

医生确认通过 `PROGRESS_NOTE_CREATED` 事件提交。`payload` 需要指定 `acknowledges_event_id`；有多个可能匹配的事项时必须指定 `loop_id`，匹配范围包括同一医生此前处理过的同键事项。如果要同时创建药敏等待，则必须指定 `loop_id` 和 `next_item_key`。例如，对 `SPEC-3001:BLOOD_CULTURE` 的确认只能建立 `SPEC-3001:SUSCEPTIBILITY`，不能改成另一份标本。已变化的事项会拒绝过期操作；并发操作在入队后变成过期时，作业显示 `ACKNOWLEDGEMENT_STALE`。提交后先查询事件处理状态，再刷新工作列表和事项详情。

等待条件按患者、就诊和 `item_key` 精确关联。当前病例约定 `item_key` 使用具体标本和检查组合，例如 `SPEC-3001:BLOOD_CULTURE`；不同标本或不同次检查必须使用不同标识。系统会检查建立等待之前已经收到的匹配结果，因此不能把同一个键长期复用于多次检查。当前演示不处理同一键下的多次修订结果：建立等待时若发现多条匹配结果，保留原计划和等待，在事件状态的 `diagnostic` 中报告 `AMBIGUOUS_RESULT`，并停止对该等待自动选择结果；需要明确选择策略后再扩展。

工具只读取调查时已接收、事件时间和来源时间均已到达的记录。查不到结果时继续等待；查询失败和匹配不明确会记录为作业错误，而不会伪造来源。演示模式下失败最多自动尝试三次，最终状态为 `FAILED`。可先检查 `GET /events/{event_id}/processing`、API 和 Worker 窗口；当前没有人工重试失败作业的界面，重新演示请使用新数据库。

## 已验证和仍需接续的工作

2026 年 11 月 27 日，在本机使用两套新 SQLite 数据库进行了实际 API 与 Worker 联调。第一套按自动模式从空库运行完整流程；第二套在药敏事件提交前停止 Worker，确认事件进入 `PENDING`，重启后恢复处理，并在人工输入确认后完成模拟封存。第一套中 B 的结果、A 的血培养和药敏结果从系统接收到待继续状态的时间分别约为 0.87、0.83 和 0.98 秒。第二套药敏事件约 15.37 秒，其中包含人为停止和重启 Worker 的时间；这只是本机演示记录，不代表实际环境性能。11 月 28 日在补充边界处理后，使用另一套新库再次运行了自动演示。

本机自动化验证覆盖跨患者、错误标本和就诊、结果先于等待、重复事件、Worker 重启、工具失败、模糊确认和交接来源。11 月 28 日完整 Python 测试为 337 项通过；原有前端测试为 35 项通过，前端构建和代码检查通过。Windows 检出文件使用 CRLF 时，前端默认格式检查会因换行符提示失败；使用 `npm run format:check -- --end-of-line crlf` 可通过。尚需接续的是 X 负责的跨患者页面、医生操作交互与真正的意图/模型接入，以及双方基于当前接口完成浏览器联调。尚未进行真实模型演示、由另一位同学独立按说明操作、完整录屏或临床系统对接。
