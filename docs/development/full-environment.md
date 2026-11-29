# 循程完整本地演示环境

使用 Docker Desktop 的 Linux 容器和 Compose，从 ClinLoop 仓库根目录运行以下 PowerShell 命令。Compose 文件使用独立项目名 `clinloop-demo`，由此生成专用网络和 PostgreSQL、Redis 数据卷。本环境只使用合成病例。

## 服务与端口

| 服务 | 用途 | 本机入口 |
| --- | --- | --- |
| Web | 生产构建的医生工作台，通过同源 `/api` 访问 API | `http://127.0.0.1:15173/?patient=P-1001` |
| API | 接入合成事件，读取患者、事项、证据和交接草稿 | `http://127.0.0.1:18000` |
| Worker | 领取 PostgreSQL 作业并保存处理结果 | Compose 私有网络 |
| MCP | 通过官方 SDK 提供只读 Streamable HTTP 工具 | `http://127.0.0.1:18001/mcp` |
| PostgreSQL 16 | 保存工作流状态、作业和审计 | Compose 私有网络 |
| Redis 7 | 独立依赖服务，提供连通性检查 | Compose 私有网络 |

Worker 通过 Compose 内部的 `http://mcp:8001/mcp` 访问 MCP。演示作业由 PostgreSQL 持久化和轮询，Redis 不参与当前作业处理。可设置 `CLINLOOP_DEMO_WEB_PORT`、`CLINLOOP_DEMO_API_PORT`、`CLINLOOP_DEMO_MCP_PORT` 修改本机端口。同一项目的 Web 到 API 连接使用固定的 Compose 内部地址。

## 启动

先确认 `docker info` 能读到服务端信息。按顺序分别运行以下命令，每条成功后继续。

```powershell
docker compose -f compose.demo.yml --profile ops config --quiet
docker compose -f compose.demo.yml up -d --wait --wait-timeout 90 postgres redis
docker compose -f compose.demo.yml --profile ops run --rm --build bootstrap
docker compose -f compose.demo.yml up -d --build --wait --wait-timeout 90 api mcp worker web
```

`bootstrap` 一次性执行 `alembic upgrade head`，然后注册两名合成患者和就诊。重复运行可补齐缺少的登记，已接入事件仍会保留。API 的 `/healthz` 检查应用进程，`/readyz` 检查数据库连接。迁移完成以 bootstrap 的退出码和 Alembic 版本为准。[Docker Compose 启动顺序](https://docs.docker.com/compose/how-tos/startup-order/)

默认使用脚本化决策。真实模型模式需要在运行 Compose 的终端显式设置 `CLINLOOP_DECISION_MODE=http`、`CLINLOOP_MODEL_ENDPOINT`、`CLINLOOP_MODEL_NAME` 和 `CLINLOOP_MODEL_API_KEY`。使用从容器可访问的 HTTPS Chat Completions 地址，并选择接受 JSON Schema 响应格式的模型。模型仅从合成医生记录和已登记事项中选择跟进事项，结果匹配和恢复仍遵循服务端的等待条件。

## 核验与演示

以下示例使用默认端口。确认当前 Alembic 版本与仓库的 head 一致，并记录 PostgreSQL 和 Redis 实际版本。

```powershell
docker compose -f compose.demo.yml ps
docker compose -f compose.demo.yml exec -T api python -m alembic current
docker compose -f compose.demo.yml exec -T api python -m alembic heads
docker compose -f compose.demo.yml exec -T postgres postgres --version
docker compose -f compose.demo.yml exec -T redis redis-server --version
docker compose -f compose.demo.yml exec -T redis redis-cli ping
curl.exe -fsS http://127.0.0.1:18000/healthz
curl.exe -fsS http://127.0.0.1:18000/readyz
curl.exe -fsS http://127.0.0.1:15173/api/v1/demo/status
```

使用官方 MCP 客户端连接容器内的服务并读取工具列表。

```powershell
docker compose -f compose.demo.yml exec -T worker python -c "import asyncio; from apps.worker.worker.mcp_client import MCPToolGateway; print([tool.name for tool in asyncio.run(MCPToolGateway('http://mcp:8001/mcp').list_tools())])"
```

打开 Web 工作台，点击「填入演示医生」。从空白演示库运行自动用例可以核对交错的患者结果、同一标本的后续等待、重复事件和交接草稿。

```powershell
docker compose -f compose.demo.yml exec -T api python scripts/run_demo.py --auto --timeout 30 --record /tmp/clinloop-a14.json
docker compose -f compose.demo.yml cp api:/tmp/clinloop-a14.json ./artifacts/clinloop-a14.json
```

如果需要验证 Worker 重启，启动独立的新病例轮次，以交互模式运行同一脚本，并在脚本提示发布药敏结果前从另一个终端执行 `docker compose -f compose.demo.yml restart worker`。工作台的项目展示页位于 `/?view=overview`。

## 排查和停止

```powershell
docker compose -f compose.demo.yml logs --tail=100 api worker mcp web
docker compose -f compose.demo.yml down
```

`down` 保留本轮数据卷。开始全新轮次时使用另一个项目名，例如将所有命令的 `docker compose -f compose.demo.yml` 统一换成 `docker compose -p clinloop-demo-run2 -f compose.demo.yml`。如果两个项目同时运行，为第二个项目设置不同的本机端口。[Docker 端口发布](https://docs.docker.com/engine/network/port-publishing/)

## 本次核查

Compose 5.1.2 通过配置解析。另用项目名 `clinloop-a14-check` 检查了卷名隔离、数据库和 Redis 未发布本机端口、Web、API 和 MCP 仅发布回环端口。Windows Docker Desktop 启动卡在本地通信文件，整套容器环境仍需实跑。

独立运行的 PostgreSQL 16.16 已完成迁移和队列验证，涵盖两个 Worker 争抢同一事件、同就诊串行和不同就诊可并行、事件与作业原子提交及处理失败回滚。独立 API、Worker 和 MCP 使用该数据库从空库跑通了七步演示。可复测专用测试库，测试只操作自行创建的临时 schema。

```powershell
$env:CLINLOOP_TEST_POSTGRES_URL = 'postgresql+psycopg://用户名@127.0.0.1:5432/专用测试库'
python -m pytest tests/worker/test_postgres_queue.py -q
```
