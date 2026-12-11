import type { EvalSummary } from './types';
import {
  Activity,
  ArrowRight,
  Cpu,
  GitBranch,
  Layers3,
  ShieldCheck,
  Terminal,
} from 'lucide-react';

export function HeroOverview({
  mode,
  summary,
}: {
  mode: string;
  summary: EvalSummary;
}) {
  const dynamicGroup =
    summary.layer1_full_corpus.groups.find(
      (g) => g.key === 'clinloop_event_dynamic',
    ) ?? summary.layer1_full_corpus.groups[0];

  return (
    <section id="overview" className="sc-hero">
      <div className="sc-hero-copy">
        <div className="sc-kicker">
          <span>厦门大学 · 《学科实践（三）》期末大作业 V2.0</span>
          <span className="environment-badge">
            <span />
            {mode}
          </span>
        </div>
        <h1>
          临床闭环助手 <span>ClinLoop</span>
        </h1>
        <p className="sc-subtitle">
          临床任务跟踪与交接智能体 —— 在跨小时、跨患者、跨系统的住院查房流程中，
          用「事件驱动挂起/恢复 + 动态只读 MCP 取证 + Deterministic Guard
          确定性守卫」，确保每一项临床计划都有据可查、有始有终。
        </p>
        <div className="sc-hero-actions">
          <a className="button primary sc-cta" href="?patient=P-1001">
            进入交互医生工作台 Demo <ArrowRight size={17} />
          </a>
          <a className="button secondary sc-cta" href="#eval">
            查看对比与消融实验
          </a>
        </div>
        <div className="disclaimer sc-disclaimer">
          <ShieldCheck size={17} />
          <span>{summary.disclaimer}</span>
        </div>
      </div>

      <div className="sc-kpi-grid">
        <article className="sc-kpi-card">
          <div className="metric-icon mint">
            <Activity size={20} />
          </div>
          <div>
            <p>100 例冻结集缺口召回率</p>
            <strong>
              {Math.round((dynamicGroup?.gap_recall ?? 1) * 100)}%
            </strong>
            <span>
              F1 {((dynamicGroup?.gap_f1 ?? 1) * 100).toFixed(1)}% · 误报{' '}
              {dynamicGroup?.false_alarms ?? 0} 次
            </span>
          </div>
        </article>
        <article className="sc-kpi-card">
          <div className="metric-icon blue">
            <Layers3 size={20} />
          </div>
          <div>
            <p>证据覆盖率与交接遗漏</p>
            <strong>
              {Math.round((dynamicGroup?.evidence_coverage ?? 1) * 100)}% /{' '}
              {Math.round((dynamicGroup?.handoff_omission_rate ?? 0) * 100)}%
            </strong>
            <span>所有告警与交接条目均绑定原始事件 ID</span>
          </div>
        </article>
        <article className="sc-kpi-card">
          <div className="metric-icon peach">
            <Terminal size={20} />
          </div>
          <div>
            <p>官方 MCP 只读临床工具</p>
            <strong>8 个工具</strong>
            <span>mcp==2.3.0 Streamable HTTP · 开源宿主即插即用</span>
          </div>
        </article>
        <article className="sc-kpi-card">
          <div className="metric-icon mint">
            <Cpu size={20} />
          </div>
          <div>
            <p>动态多步取证与双患者恢复</p>
            <strong>2 步 / 3 步分叉</strong>
            <span>
              <GitBranch size={12} /> 跨患者隔离 · 重复 409 · 药敏二次恢复
            </span>
          </div>
        </article>
      </div>
    </section>
  );
}
