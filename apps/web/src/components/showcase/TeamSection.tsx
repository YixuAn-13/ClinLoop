import { ArrowRight, CheckCircle2, Users } from 'lucide-react';

const REPRO_COMMANDS = `# 1. 安装 Python 3.12+ 与前端锁定依赖（Windows 零 Docker）
.\\scripts\\dev.ps1 install -Dev

# 2. 一键启动 MCP + API + Worker + 展示站（动态调查模式）
.\\scripts\\start_demo.ps1

# 3. 完整自动化回归验收（后端 380+、前端 46+、构建与评测冒烟）
.\\.venv\\Scripts\\python.exe -m scripts.verify_release`;

export function TeamSection() {
  return (
    <section id="team" className="sc-section">
      <div className="sc-section-head">
        <p className="eyebrow">TEAM DIVISION & REPRODUCIBILITY</p>
        <h2>团队分工、AI 协同与 Windows 零 Docker 复现</h2>
        <p>
          基于原 ClinLoop 工程进行二人明确白名单分工，各自结合 AI
          编程助手独立分支推进、交叉复核，全程可追溯至真实 Git 提交。
        </p>
      </div>

      <div className="sc-team-grid">
        <article className="sc-team-card">
          <div className="sc-team-head">
            <span className="badge neutral">
              <Users size={12} /> &nbsp;成员 M · @LiuCoding
            </span>
            <h3>底座持久化 · MCP 宿主扩展 · 演示控制与交叉复核</h3>
          </div>
          <ul>
            <li>
              <CheckCircle2 size={14} />
              <span>
                持久化作业队列、双患者异步恢复与独立 PostgreSQL 16.16
                并发队列验证
              </span>
            </li>
            <li>
              <CheckCircle2 size={14} />
              <span>
                官方 <code>mcp==2.3.0</code> 只读工具扩展（
                <code>orders/consults</code>）与开源宿主扩展包（含 MCP Inspector
                实跑截图）
              </span>
            </li>
            <li>
              <CheckCircle2 size={14} />
              <span>
                演示导演后端接口 <code>/api/v1/demo/scenario/*</code> 与 Windows
                一键启动脚本 <code>start_demo.ps1</code>
              </span>
            </li>
            <li>
              <CheckCircle2 size={14} />
              <span>候选分支独立交叉复核与架构/MCP 讲解审校</span>
            </li>
          </ul>
        </article>

        <article className="sc-team-card">
          <div className="sc-team-head">
            <span className="badge green">
              <Users size={12} /> &nbsp;成员 X · @YixuAn-13
            </span>
            <h3>动态多步 Agent · 对比消融评测 · 展示站美化与答辩总控</h3>
          </div>
          <ul>
            <li>
              <CheckCircle2 size={14} />
              <span>
                项目 V2.0 总蓝图拍板、仓库治理与空 SQLite / 独立 MCP 独立复验
              </span>
            </li>
            <li>
              <CheckCircle2 size={14} />
              <span>
                轻量动态多步工具调查器（<code>investigator.py</code>，≤6 步/30s
                预算、双路径分叉与反幻觉证据校验）
              </span>
            </li>
            <li>
              <CheckCircle2 size={14} />
              <span>
                100 例全量机制消融（去记忆 / 仅交接 / 动态工具）与 16 例 4
                选项真实 LLM 对照框架及数据导出
              </span>
            </li>
            <li>
              <CheckCircle2 size={14} />
              <span>
                医生工作台视觉升级、演示导演栏集成、6 板块课程展示网站及答辩
                PPT/视频总控
              </span>
            </li>
          </ul>
        </article>
      </div>

      <div className="sc-repro-card">
        <div className="sc-repro-head">
          <div>
            <h3>三步复现完整本地演示（Windows · SQLite · 零 Docker）</h3>
            <p>
              启动后浏览器访问 <code>http://127.0.0.1:5173/?view=overview</code>{' '}
              查看展示站，或直接进入工作台通过导演控制栏一键推进 7 步演练。
            </p>
          </div>
          <a className="button primary" href="?patient=P-1001">
            立即打开工作台 <ArrowRight size={16} />
          </a>
        </div>
        <pre className="raw-record">{REPRO_COMMANDS}</pre>
      </div>
    </section>
  );
}
