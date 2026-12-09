# 临床闭环助手（ClinLoop）· 临床任务跟踪与交接智能体

> 厦门大学《学科实践（三）》期末大作业（V2.0 课程工程版）。本项目基于原 ClinLoop 临床工作流原型二次开发，全部使用合成病例数据，用于验证长程事件驱动 Agent、MCP 只读取证与确定性安全守卫机制，不构成真实临床部署或临床有效性证明。

## 快速入口（V2.0 唯一生效文档）

- **V2.0 项目设计蓝图与工程计划书**：[docs/course-v2/00_V2.0_项目设计蓝图与工程实现计划书.md](docs/course-v2/00_V2.0_项目设计蓝图与工程实现计划书.md)
- **成员 M 专属 AI 执行任务书（`@LiuCoding`）**：[docs/course-v2/01_成员M_AI协作执行任务书.md](docs/course-v2/01_成员M_AI协作执行任务书.md)
- **成员 X 专属 AI 执行任务书（`@YixuAn-13`，全程零 Docker）**：[docs/course-v2/02_成员X_AI协作执行任务书.md](docs/course-v2/02_成员X_AI协作执行任务书.md)
- **本地接口与演示说明**：[docs/M成员_本地演示与接口说明.md](docs/M成员_本地演示与接口说明.md) · [docs/contracts/demo-api.md](docs/contracts/demo-api.md)
- **历史原设计与归档资料**：[docs/_legacy/](docs/_legacy/)（原母项目分支 `main`、`foundation`、`feat-task5-8-agent-runtime`、`feat/doctor-console-eval` 均原样保留在仓库历史中）

## 1. 我们在解决什么问题

住院医生查房时提出跟进计划，检验结果往往在数小时后返回，期间医生需要切换多名患者甚至换班。**临床闭环助手**在模拟医院信息环境中持续追踪医生提出的 `Clinical Intent` 与 `Open Loop`：

- **异步挂起与跨患者恢复**：结果到达后只唤醒匹配患者、就诊与标本的待办，过滤错误标本与重复事件（`409`）。
- **官方 MCP 只读取证（`mcp==2.3.0`）**：通过 8 个作用域只读工具核对检验、病程、医嘱与会诊记录，每条结论绑定原始证据 ID。
- **医生在环与安全守卫（Deterministic Guard）**：不做自动诊断、不自动开立/修改医嘱、不自动关闭高风险任务；所有正式状态变更与交接封存均经确定性守卫与医生确认。

## 2. 仓库目录结构

```text
apps/
  api/          FastAPI 业务与演示服务（事件接入、待继续列表、证据回跳、交接草稿）
  worker/       持久化异步 Worker、模型决策端口、动态调查器与安全守卫接入
  mcp_server/   官方 Python MCP SDK Streamable HTTP 只读工具服务（8 工具）
  web/          React + Vite 课程作品展示网站 & 临床闭环医生工作台
packages/
  contracts/    共享 Pydantic 契约
  domain/       状态机、Deterministic Guard、领域规则
  fixtures/     双患者合成病例种子与演示事件
eval/           合成轨迹生成、回放、对照基线与消融评测
docs/
  course-v2/    V2.0 正式蓝图与 M/X 分工任务书
  contracts/    API 契约
  _legacy/      历史旧文档归档
scripts/        Windows 本地开发、演示与回归验收脚本
tests/          后端、MCP、Worker 与集成测试套件
```

## 3. Windows 零 Docker 本地快速启动（SQLite）

前置环境：**Python 3.12+**、**Node.js 22+**、PowerShell。

```powershell
# 1. 创建 Python 3.12 环境并安装前后端依赖
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -e . --group dev
npm --prefix apps/web ci --workspaces=false --no-audit --no-fund

# 2. 初始化全新合成演示库（双患者 P-1001 / P-1002）
.\scripts\dev.ps1 seed -DatabasePath 'artifacts/demo-01.sqlite3'

# 3. 分别启动 API、Worker、Web（可选第 4 窗口启动独立 MCP 服务）
.\scripts\dev.ps1 api    -DatabasePath 'artifacts/demo-01.sqlite3'
.\scripts\dev.ps1 worker -DatabasePath 'artifacts/demo-01.sqlite3'
.\scripts\dev.ps1 web
```

打开浏览器访问：
- 作品展示页：`http://127.0.0.1:5173/?view=overview`
- 医生工作台：`http://127.0.0.1:5173/?patient=P-1001`

一键全套回归验收：

```powershell
.\.venv\Scripts\python.exe -m scripts.verify_release
```

可选容器与独立 PostgreSQL 16 说明见 [docs/development/full-environment.md](docs/development/full-environment.md)。

## 4. 团队分支与协作约定

- **主集成分支（默认分支）**：`course/v2-final`（由 M 与 X 通过 PR 合入，保持测试全绿）
- **成员 M 开发分支**：`course/m-v2`（底座加固、MCP 工具扩展、演示导演 API、开源宿主扩展包、交叉复核）
- **成员 X 开发分支**：`course/x-v2`（动态多步调查器、对照消融实验、工作台美化与展示网站、答辩收口）
- **历史基线保留**：`course/m-demo`（`ed37293`）、`feat/doctor-console-eval`（`2795b56`）、`feat-task5-8-agent-runtime`、`foundation`、`main`。
