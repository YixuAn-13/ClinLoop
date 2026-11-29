# 循程：M 成员本地演示与接口说明

这份说明对应 `course/m-demo` 工作目录。它在原项目基础上接通了两名合成患者的事件接入、等待与恢复、结果来源追踪和交接草稿。项目运行的核心是：医生提出计划后，系统把尚未满足的条件保存下来；另一项检查完成时，只恢复与该患者、就诊和检查相匹配的事项，再把原计划和新结果交还给医生。

## 当前能演示什么

1. 两名患者分别产生查房计划，系统保存原话、负责人、就诊和等待的检查。
2. 患者 B 的结果先到，医生的跨患者待继续列表出现 B；A 继续等待。A 的另一标本结果到达时，不会唤醒 A 的计划。
3. A 的血培养结果到达后，A 和 B 都在列表中。重复提交同一事件会返回 `409`，不会增加第二条记录。
4. 模拟医生确认 A 的结果，系统记录这次响应，并建立同一标本的药敏等待。药敏结果到达后，A 再次进入列表，可以查到原计划、结果来源、证据和两次运行之间的关联。
5. 生成 A 的交接草稿，草稿包含尚需跟进的事项和对应来源。逐步演示允许操作者核对后执行封存；自动演示保留草稿。

默认使用脚本化模式。真实模型模式读取医生原话和该次就诊可选的已登记检查，返回一个候选检查或空结果。后台核对候选检查后保存等待条件，后续结果、医生确认、状态转换和交接仍由服务端执行。启动模式可在工作台和 `GET /api/v1/demo/status` 核对，每个事件的执行模式随作业保存。

```mermaid
flowchart LR
    A["查房、医嘱、执行、检验、病程"] --> B["API 保存事件与作业"]
    B --> C[("SQLite 或 PostgreSQL")]
    C --> D["Worker 恢复等待事项"]
    D --> E["同就诊同标本的只读取证"]
    E --> D
    D --> C
    D --> H["可选模型：识别查房意图"]
    H --> D
    C --> F["跨患者待我继续"]
    F --> G["医生确认、二次等待、交接"]
    G --> B
```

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

工作台地址为 `http://127.0.0.1:5173/?patient=P-1001`，项目展示页为 `http://127.0.0.1:5173/?view=overview`。进入工作台后点击「填入演示医生」。在「待我继续」打开事项，即可切到对应患者和就诊，查看原始结果，提交「确认结果」或「确认并等待药敏」。确认成功后才会显示下一阶段。完成使用后在各窗口按 `Ctrl+C`。

## 启用真实模型或独立 MCP

本地验证使用 [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) 和 [Qwen2.5 1.5B Instruct 的 Q4_K_M 权重](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF)。模型文件约 1.12 GB。将官方 Windows 版本解压到独立目录，用下面的命令启动。替换为本机的模型实际路径。

```powershell
.\llama-server.exe -m '.\qwen2.5-1.5b-instruct-q4_k_m.gguf' --alias Qwen2.5-1.5B-Instruct-Q4_K_M --host 127.0.0.1 --port 18532 -c 8192 -t 4 --no-webui
```

在 API 和 Worker 的启动窗口分别设置以下变量，再执行前面的启动命令。

```powershell
$env:CLINLOOP_DECISION_MODE = 'http'
$env:CLINLOOP_MODEL_ENDPOINT = 'http://127.0.0.1:18532/v1/chat/completions'
$env:CLINLOOP_MODEL_NAME = 'Qwen2.5-1.5B-Instruct-Q4_K_M'
```

团队若指定在线服务，把地址改为支持 JSON Schema 的 HTTPS Chat Completions 端点，把模型名改为该服务的模型标识，并在本机设置 `CLINLOOP_MODEL_API_KEY`。仅提交合成病例。模型调用有时限，异常会显示独立错误。使用离线脚本模式时，两端设回 `CLINLOOP_DECISION_MODE=scripted`。

默认进程内读取证据。要验证独立 MCP，在完成迁移后以同一个数据库文件运行 `dev.ps1 mcp -DatabasePath 'artifacts/demo-01.sqlite3'`，并在 Worker 启动前设置 `CLINLOOP_MCP_ENDPOINT=http://127.0.0.1:8001/mcp`。MCP 仅提供只读工具，应用会用事件库核对返回的来源。[完整容器环境](development/full-environment.md)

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
.\.venv\Scripts\python.exe -m scripts.run_demo --auto --timeout 40 --record artifacts/demo-run.json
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
| 查看仍在等待的事项 | `GET /worklist/waiting` | 使用同一医生身份头，返回该医生当前等待的检查和原计划。 |
| 查看原计划和事项证据 | `GET /loops/{loop_id}` | 返回事项、意图原文和证据摘要。 |
| 回看原始证据 | `GET /evidence/{evidence_id}/source` | 返回证据对应的原始事件，包括患者、就诊、来源和内容。 |
| 查看恢复轨迹 | `GET /loops/{loop_id}/trace` | 返回触发事件、工具调用、结果引用及 `resumed_from_run_id`。 |
| 生成、读取和封存交接 | `POST /patients/{patient_id}/handoff/draft?encounter_id=...`、`GET /handoff/{handoff_id}`、`POST /handoff/{handoff_id}/seal` | 草稿按就诊读取事项和证据；医生确认封存仍使用原有审核规则。 |

`worklist` 每项包含患者、就诊、事项、原计划及实际结果的标识，以及 `item_key`、`plan_text`、`result_summary`、`ready_at` 和可空的 `next_item_key`。列表的去重依据是具体事项和结果。

医嘱与执行分别由 `ORDER_UPDATED` 事件的 `payload.stage=ORDER` 和 `EXECUTION` 区分。已知的独立交接记录使用 `HANDOFF_STARTED` 和 `payload.item_keys`。缺口复核只使用在该交接检查点已可见的同患者、同就诊、同事项记录。医嘱、执行、医生响应缺口须有明确到期时间，例如查房事件 `payload.expected_by`。缺口需要医生审核，结果返回只会触发续办提醒。

医生确认通过 `PROGRESS_NOTE_CREATED` 事件提交。`payload` 需要指定 `acknowledges_event_id`；有多个可能匹配的事项时必须指定 `loop_id`，匹配范围包括同一医生此前处理过的同键事项。如果要同时创建药敏等待，则必须指定 `loop_id` 和 `next_item_key`。例如，对 `SPEC-3001:BLOOD_CULTURE` 的确认只能建立 `SPEC-3001:SUSCEPTIBILITY`，不能改成另一份标本。已变化的事项会拒绝过期操作；并发操作在入队后变成过期时，作业显示 `ACKNOWLEDGEMENT_STALE`。提交后先查询事件处理状态，再刷新工作列表和事项详情。

等待条件按患者、就诊和 `item_key` 精确关联。当前病例约定 `item_key` 使用具体标本和检查组合，例如 `SPEC-3001:BLOOD_CULTURE`；不同标本或不同次检查必须使用不同标识。系统会检查建立等待之前已经收到的匹配结果，因此不能把同一个键长期复用于多次检查。当前演示不处理同一键下的多次修订结果：建立等待时若发现多条匹配结果，保留原计划和等待，在事件状态的 `diagnostic` 中报告 `AMBIGUOUS_RESULT`，并停止对该等待自动选择结果；需要明确选择策略后再扩展。

工具只读取调查时已接收、事件时间和来源时间均已到达的记录。查不到结果时继续等待；查询失败和匹配不明确会记录为作业错误，而不会伪造来源。演示模式下失败最多自动尝试三次，最终状态为 `FAILED`。可先检查 `GET /events/{event_id}/processing`、API 和 Worker 窗口；当前没有人工重试失败作业的界面，重新演示请使用新数据库。

## 复现与验收

演示需使用新数据库。脚本输出的 JSON 记录实际作业状态、用时、当前事项和交接来源。浏览器复核可使用 `scripts.browser_demo`，需要安装 Playwright、系统 Chrome，以及录屏所需的 Playwright FFmpeg。原始演练数据和录屏与代码包分发。另一位同学按文档独立启动后的结果应另外记录。

版本用于课程合成病例验证。真实模型目前参与查房意图选择。该版本的缺口复核由显式交接快照触发，稳定性、对照评测和消融记录按各次运行提供，不能视为真实临床部署或效果证据。
