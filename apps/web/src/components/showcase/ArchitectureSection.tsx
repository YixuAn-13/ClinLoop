import { ShieldCheck } from 'lucide-react';

const UPGRADES = [
  {
    dim: '事件与任务持久化',
    before: '内存 WorkflowMemory + 静态种子，重启后丢失等待状态',
    after: 'SQLite / PostgreSQL 事务同写事件与作业，支持断电重启恢复与并发抢占',
  },
  {
    dim: '调查与工具调用',
    before: '固定 plan_for_event，见到任何检验事件直接硬编码告警',
    after:
      '轻量动态多步调查器（≤6 步/30s），按工具观察分叉（2 步提前停 vs 3 步追查医嘱）',
  },
  {
    dim: 'MCP 协议与外部宿主',
    before: '仅进程内函数注册表，无网络协议与外部接入',
    after:
      '官方 mcp==2.3.0 Streamable HTTP 独立服务（8 只读工具）+ 开源宿主可加载扩展包',
  },
  {
    dim: '医生工作台与演示',
    before: '单患者静态预览，需手动多终端敲命令推进',
    after:
      '双患者跨视图待继续列表 + 课堂一键演示导演栏（1/7→7/7）+ 6 板块展示站',
  },
  {
    dim: '实验与消融评测',
    before: '仅 mock 管线与单选项试点，缺少消融验证',
    after:
      '100 例 4 组+动态策略冻结回归 + 16 例 4 选项（含 3 干扰项）真实 LLM 对照框架',
  },
];

const GUARDS = [
  '不做自动诊断或治疗推荐',
  '模型仅输出受限 JSON 候选，无状态直写权限',
  '每条结论强校验来源于真实 ToolObservation',
  '高风险闭环与交接封存必须经医生显式确认',
];

export function ArchitectureSection() {
  return (
    <section id="architecture" className="sc-section">
      <div className="sc-section-head">
        <p className="eyebrow">ARCHITECTURE & SECONDARY DEVELOPMENT</p>
        <h2>系统架构与二次开发演进</h2>
        <p>
          沿用原 ClinLoop 的临床业务边界，将「不确定取证」交给受控动态
          Agent，将「状态机、权限与封存」锁死在确定性守卫中。
        </p>
      </div>

      <div className="sc-arch-card">
        <svg
          className="sc-arch-svg"
          viewBox="0 0 960 290"
          role="img"
          aria-label="临床闭环助手 V2.0 系统架构图"
        >
          <defs>
            <marker
              id="arrow"
              viewBox="0 0 10 10"
              refX="8"
              refY="5"
              markerWidth="6"
              markerHeight="6"
              orient="auto-start-reverse"
            >
              <path d="M 0 1 L 10 5 L 0 9 z" fill="#146b5c" />
            </marker>
          </defs>

          <rect
            x="16"
            y="28"
            width="195"
            height="104"
            rx="12"
            fill="#edf7f2"
            stroke="#146b5c"
            strokeWidth="1.5"
          />
          <text
            x="113"
            y="58"
            textAnchor="middle"
            fontSize="13"
            fontWeight="700"
            fill="#122e38"
          >
            React 展示站 &amp; 工作台
          </text>
          <text x="113" y="80" textAnchor="middle" fontSize="11" fill="#4f6b75">
            跨患者待继续 · 证据回跳
          </text>
          <text
            x="113"
            y="100"
            textAnchor="middle"
            fontSize="11"
            fill="#4f6b75"
          >
            导演控制栏 1/7→7/7
          </text>

          <rect
            x="252"
            y="28"
            width="195"
            height="104"
            rx="12"
            fill="#ffffff"
            stroke="#8cb6aa"
            strokeWidth="1.5"
          />
          <text
            x="349"
            y="58"
            textAnchor="middle"
            fontSize="13"
            fontWeight="700"
            fill="#122e38"
          >
            FastAPI 业务与控制层
          </text>
          <text x="349" y="80" textAnchor="middle" fontSize="11" fill="#4f6b75">
            POST /events（202/409）
          </text>
          <text
            x="349"
            y="100"
            textAnchor="middle"
            fontSize="11"
            fill="#4f6b75"
          >
            /worklist · /scenario/step
          </text>

          <rect
            x="488"
            y="28"
            width="210"
            height="104"
            rx="12"
            fill="#f0f6fb"
            stroke="#3b78a8"
            strokeWidth="1.5"
          />
          <text
            x="593"
            y="58"
            textAnchor="middle"
            fontSize="13"
            fontWeight="700"
            fill="#122e38"
          >
            持久化 Worker + 动态调查器
          </text>
          <text x="593" y="80" textAnchor="middle" fontSize="11" fill="#4f6b75">
            查房意图识别（多选项/脚本）
          </text>
          <text
            x="593"
            y="100"
            textAnchor="middle"
            fontSize="11"
            fill="#4f6b75"
          >
            ≤6 步动态工具循环 + 30s 预算
          </text>

          <rect
            x="738"
            y="28"
            width="206"
            height="104"
            rx="12"
            fill="#fbf8ef"
            stroke="#b5832e"
            strokeWidth="1.5"
          />
          <text
            x="841"
            y="58"
            textAnchor="middle"
            fontSize="13"
            fontWeight="700"
            fill="#122e38"
          >
            Deterministic Guard
          </text>
          <text x="841" y="80" textAnchor="middle" fontSize="11" fill="#6f5722">
            状态机校验 · 证据源核对
          </text>
          <text
            x="841"
            y="100"
            textAnchor="middle"
            fontSize="11"
            fill="#6f5722"
          >
            医生审核 · 交接封存审计
          </text>

          <rect
            x="252"
            y="174"
            width="195"
            height="86"
            rx="12"
            fill="#ffffff"
            stroke="#cbd8de"
            strokeWidth="1.5"
          />
          <text
            x="349"
            y="205"
            textAnchor="middle"
            fontSize="13"
            fontWeight="700"
            fill="#122e38"
          >
            SQLite / PostgreSQL 16
          </text>
          <text
            x="349"
            y="226"
            textAnchor="middle"
            fontSize="11"
            fill="#4f6b75"
          >
            Events · Loops · Waits · Runs
          </text>
          <text
            x="349"
            y="244"
            textAnchor="middle"
            fontSize="11"
            fill="#4f6b75"
          >
            事务同写作业 · 重启可恢复
          </text>

          <rect
            x="488"
            y="174"
            width="210"
            height="86"
            rx="12"
            fill="#122e38"
            stroke="#146b5c"
            strokeWidth="1.5"
          />
          <text
            x="593"
            y="205"
            textAnchor="middle"
            fontSize="13"
            fontWeight="700"
            fill="#ffffff"
          >
            官方 MCP 只读工具服务
          </text>
          <text
            x="593"
            y="226"
            textAnchor="middle"
            fontSize="11"
            fill="#a8d8ca"
          >
            mcp==2.3.0 · Streamable HTTP
          </text>
          <text
            x="593"
            y="244"
            textAnchor="middle"
            fontSize="11"
            fill="#a8d8ca"
          >
            8 个作用域只读工具 (/mcp)
          </text>

          <rect
            x="738"
            y="174"
            width="206"
            height="86"
            rx="12"
            fill="#edf7f2"
            stroke="#146b5c"
            strokeDasharray="5 4"
            strokeWidth="1.5"
          />
          <text
            x="841"
            y="205"
            textAnchor="middle"
            fontSize="13"
            fontWeight="700"
            fill="#122e38"
          >
            开源宿主扩展包
          </text>
          <text
            x="841"
            y="226"
            textAnchor="middle"
            fontSize="11"
            fill="#4f6b75"
          >
            Claude Code / Codex / Inspector
          </text>
          <text
            x="841"
            y="244"
            textAnchor="middle"
            fontSize="11"
            fill="#4f6b75"
          >
            .mcp.json + 临床调查 Skill
          </text>

          <line
            x1="211"
            y1="80"
            x2="250"
            y2="80"
            stroke="#146b5c"
            strokeWidth="1.8"
            markerEnd="url(#arrow)"
          />
          <line
            x1="447"
            y1="80"
            x2="486"
            y2="80"
            stroke="#146b5c"
            strokeWidth="1.8"
            markerEnd="url(#arrow)"
          />
          <line
            x1="698"
            y1="80"
            x2="736"
            y2="80"
            stroke="#146b5c"
            strokeWidth="1.8"
            markerEnd="url(#arrow)"
          />
          <line
            x1="349"
            y1="132"
            x2="349"
            y2="172"
            stroke="#146b5c"
            strokeWidth="1.6"
            markerEnd="url(#arrow)"
          />
          <line
            x1="593"
            y1="132"
            x2="593"
            y2="172"
            stroke="#146b5c"
            strokeWidth="1.6"
            markerEnd="url(#arrow)"
          />
          <line
            x1="488"
            y1="217"
            x2="449"
            y2="217"
            stroke="#146b5c"
            strokeWidth="1.6"
            markerEnd="url(#arrow)"
          />
          <line
            x1="738"
            y1="217"
            x2="700"
            y2="217"
            stroke="#146b5c"
            strokeWidth="1.6"
            strokeDasharray="4 3"
            markerEnd="url(#arrow)"
          />
        </svg>

        <div className="sc-guard-strip">
          {GUARDS.map((item) => (
            <span key={item} className="sc-guard-pill">
              <ShieldCheck size={14} />
              {item}
            </span>
          ))}
        </div>
      </div>

      <div className="sc-table-wrap">
        <table className="sc-table">
          <thead>
            <tr>
              <th>演进维度</th>
              <th>原 ClinLoop 基线（2795b56）</th>
              <th>课程 V2.0 二次开发升级</th>
            </tr>
          </thead>
          <tbody>
            {UPGRADES.map((row) => (
              <tr key={row.dim}>
                <td>
                  <strong>{row.dim}</strong>
                </td>
                <td className="muted-cell">{row.before}</td>
                <td>{row.after}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
