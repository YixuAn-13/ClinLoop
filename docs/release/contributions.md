# 临床闭环助手（ClinLoop）· 团队分工与来源说明

> 课程：厦门大学《学科实践（三）》期末大作业（V2.0）
> 协作仓库：`https://github.com/YixuAn-13/ClinLoop`（主集成分支：`course/v2-final`）
> 成员：**成员 M（`@LiuCoding`）**、**成员 X（`@YixuAn-13`）**

## 1. 原项目来源与历史保留

- 本项目 Fork 自原 ClinLoop 临床工作流原型（`legend91019/ClinLoop`），原 4 条历史分支（`main`、`foundation`、`feat-task5-8-agent-runtime`、`feat/doctor-console-eval`）均完整保留在仓库历史中，未做改写。
- 全部病例与评测数据均为合成数据；项目仅用于验证长程事件驱动 Agent、MCP 只读取证与确定性安全守卫机制，不构成真实医院临床部署或临床有效性证明。

## 2. 团队成员个人贡献矩阵（可追溯至真实 PR 与 Git 提交）

| 维度 | 成员 M（`@LiuCoding`） | 成员 X（`@YixuAn-13`） |
| --- | --- | --- |
| **主导分支与关键 PR** | `course/m-demo`（`ed37293`）、`course/m-v2` → **PR #2**（`74d3618`） | `course/v2-final` 建库（`71d792c`、`c4359b8`）、`course/x-v2` → **PR #3**（`66faa8b`） |
| **核心工程模块** | • 持久化数据库作业队列、双患者等待/恢复/药敏依赖与交接草稿闭环<br>• 官方 `mcp==2.3.0` Streamable HTTP 只读工具服务与 `get_scoped_orders/consults` 扩展<br>• 课堂演示导演控制栏后端 API（`/api/v1/demo/scenario/{state,step,reset}`）与 OpenAPI 导出<br>• 开源 Agent 宿主可加载 MCP 扩展包（`extensions/mcp-host-kit/`、验证脚本与 MCP Inspector 实跑截图）<br>• Windows 本地依赖修复（`scripts/dev.ps1`）与一键演示启动脚本（`scripts/start_demo.ps1`） | • V2.0 总蓝图拍板、文件白名单治理、旧文档归档与空 SQLite/独立 MCP 独立复验<br>• 轻量动态多步工具调查器（`packages/contracts/investigation.py`、`apps/worker/worker/investigator.py`）：≤6 步/30s 预算、双路径分叉与反幻觉证据 ID 强校验<br>• 公平多选项评测与消融框架（`eval/`：每例 3 干扰项+1 目标、去记忆与动态工具开关、100 例全量 + 16 例真实 Gemini 3.5 Flash Lite 五组对照实跑及 `evalSummary.json` 导出）<br>• 医生工作台视觉升级、`DemoDirectorBar` 前端集成、增强动态轨迹时间轴与 6 板块课程作品展示网站（`apps/web/`） |
| **验证与质量保障** | • 380 项后端回归 + 独立 PostgreSQL 16.16 并发队列 3 项测试<br>• 本地 Qwen2.5 1.5B 历史录屏与 M5 候选分支独立交叉复核 | • 独立克隆复验 369→390 项后端 + 46 项前端 Vitest + 独立 MCP 29 次 `200 OK`<br>• 双人零冲突联调（7 步动态 MCP + 封存 + 重置）与最终冻结收口 |
| **答辩与交付物** | • 审校架构图、MCP 宿主扩展讲解与分工签认（M6） | • 13 页答辩 PPT、5 分钟演示视频制作与提交件总控（X6） |

## 3. AI 协同开发实践

- 两位成员严格按 V2.0 **目录与文件写入白名单** 各自结合 AI 编程助手在独立分支并行推进，通过冻结共享契约（`get_scoped_orders/consults` 与 `/api/v1/demo/scenario/*`）实现零冲突合并。
- 双方 AI 交叉 Review 规划文档并一次性对齐 5 处契约口径（`c4359b8`），所有代码合入均以 `scripts.verify_release` 退出码 `0` 与实机端到端验证为准，拒绝未经实跑的“口头通过”。
