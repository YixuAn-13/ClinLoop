# V2.0 成员 M 接入说明

工作分支 `course/m-v2`，基于线上团队集成提交 `course/v2-final @ 71d792c`。该提交基于已复验的 `course/m-demo @ ed37293`，并纳入 V2.0 任务书。

## 本地启动

```powershell
.\scripts\dev.ps1 install -Dev
.\scripts\start_demo.ps1
```

打开项目总览 `http://127.0.0.1:5173/?view=overview` 或医生工作台 `http://127.0.0.1:5173/?patient=P-1001`。按 Ctrl+C 退出。默认使用脚本化决策和独立 MCP，启动时清空专用 `artifacts/demo-live.sqlite3` 的演示记录。复用上一轮时传 `-Fresh:$false`，临时使用进程内 MCP 读取时传 `-WithMcp:$false`。真实模型运行先设置 `CLINLOOP_MODEL_ENDPOINT` 和 `CLINLOOP_MODEL_NAME`，再传 `-Mode http`。脚本默认传递 `CLINLOOP_INVESTIGATION_MODE=dynamic` 给 Worker，由 X 的调查器在合入后读取。

## 演示控制

| 方法 | 路径 | 返回与前端用法 |
| --- | --- | --- |
| GET | `/api/v1/demo/scenario/state` | `total_steps`、`current_step`、`steps`。`current_step` 为已连续完成的步骤数，从 0 开始。 |
| POST | `/api/v1/demo/scenario/step` | 可传 `{"step": 1}` 或省略请求体。返回 `step`、`event_ids`、`summary`、`state`。第 4 步附 `duplicate_check_status: 409`，第 7 步附 `handoff_id`。 |
| POST | `/api/v1/demo/scenario/reset` | 重置专用合成 SQLite 库并重新登记两人，返回第 0 步。SQLite 文件名须以 `demo` 或 `review` 开头。 |

推进请求沿用事件接入和作业队列。事件提交后可能仍为 `PENDING`，工作台轮询 state 到本步 `DONE` 后即可推进，也可用 `GET /api/v1/events/{event_id}/processing` 查看处理状态。重复推进同一步返回已有结果。第 5 步识别工作台已提交的同标本确认。第 7 步创建真实交接草稿，可用 `handoff_id` 打开，封存由演示医生核对后执行。演示关闭时返回 404。见 [OpenAPI](../../apps/api/openapi.json) 与[第 4、7 步实跑响应](m-v2-scenario-responses.json)。

## 动态调查与外部宿主

`RepositoryTools` 与 `NetworkWorkflowTools` 均提供 `get_scoped_orders(scope)` 和 `get_scoped_consults(scope)`。两个方法返回 `ToolObservation`，沿用就诊、时间和检查范围。独立 MCP 的结果还会与本地事件库比对。外部宿主配置、复验命令和合成病例实测记录见 [MCP 宿主扩展](../../extensions/mcp-host-kit/README.md)。

## M 侧实测

- Windows 安装开发依赖，Python 3.14 运行 `python -m scripts.verify_release` 通过。后端 377 项通过，3 项 PostgreSQL 专用用例在常规回归中跳过。前端 43 项通过，构建与 8 例脚本评测冒烟通过。
- 本地四服务启动后通过 Web 代理推进七步。B 先出现，另一标本未唤醒 A。医生确认后 A 暂时退出，药敏到达后再次出现。实际生成交接草稿、调用封存，重置回第 0 步后重新推进。浏览器可打开总览和工作台。Ctrl+C 后三个端口释放，Worker 退出。
- 外部 Python MCP SDK 调用全部 8 个只读工具。合成病例的血培养结果为 `EVT-1002`，医嘱、采集记录为 `EVT-1001-ORDER` 和 `EVT-1001-EXECUTION`。MCP Inspector 实际查询同一结果，见[实跑截图](../../extensions/mcp-host-kit/evidence/inspector-blood-culture.png)。
- X 的最终分支、展示站、实验汇总和答辩页到位后再联合复核并签认贡献。课程演示使用 Windows 和 SQLite。

## 答辩的后端与 MCP 讲解

查房计划进入 API 后，系统在同一事务保存事件和后台作业。等待条件存在数据库中，医生可以继续看别的患者。检验事件到达时，Worker 按患者、就诊和标本匹配，只唤醒对应待办。医生确认后可以建立同标本药敏等待。药敏回来时，工作台能回到原计划、原始结果和本次调查记录。

外部宿主通过独立 MCP 连接同一份合成病例，使用 8 个只读工具查询检验、医嘱、会诊和病程等来源。用血培养演示时，外部宿主可拿到 `EVT-1002`，再查询是否有医生响应。交接在医生工作台校对和封存。
