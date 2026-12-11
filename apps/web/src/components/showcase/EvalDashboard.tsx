import { AlertTriangle, BarChart3, FlaskConical } from 'lucide-react';
import type { EvalSummary } from './types';

function pct(value: number): string {
  return `${(value * 100).toFixed(1)}%`;
}

export function EvalDashboard({ summary }: { summary: EvalSummary }) {
  const { dataset, layer1_full_corpus: l1, layer2_real_llm_16: l2 } = summary;
  const maxTools = Math.max(
    1,
    ...l1.groups.map((g) => g.avg_tool_calls_per_case),
  );

  return (
    <section id="eval" className="sc-section">
      <div className="sc-section-head">
        <p className="eyebrow">BENCHMARK & ABLATION STUDY</p>
        <h2>对比与消融实验（冻结可复现数据）</h2>
        <p>
          冻结 100 例合成轨迹（Seed <code>{dataset.seed}</code> · SHA-256{' '}
          <code>{dataset.dataset_sha256.slice(0, 12)}…</code>），覆盖 25
          正常病例与 4 类流程缺口（Plan→Order / Order→Execution / Result→Ack /
          Evidence→Handoff），所有指标如实汇报，绝不以 mock 充当真实模型结论。
        </p>
      </div>

      <div className="sc-eval-panel">
        <div className="sc-eval-subhead">
          <h3>
            <BarChart3 size={16} /> 第一层：100 例冻结全量机制对比与消融（0
            成本可复现）
          </h3>
          <span className="badge green">实跑已完成</span>
        </div>

        <div className="sc-bars-grid">
          {l1.groups.map((group) => (
            <div key={group.key} className="sc-bar-card">
              <div className="sc-bar-title">
                <strong>{group.label}</strong>
                <span>{group.description}</span>
              </div>
              <div className="sc-bar-metrics">
                <div className="sc-bar-row">
                  <span>缺口 F1</span>
                  <div className="sc-bar-track">
                    <div
                      className="sc-bar-fill mint"
                      style={{ width: `${Math.max(2, group.gap_f1 * 100)}%` }}
                    />
                  </div>
                  <strong>{pct(group.gap_f1)}</strong>
                </div>
                <div className="sc-bar-row">
                  <span>证据覆盖</span>
                  <div className="sc-bar-track">
                    <div
                      className="sc-bar-fill blue"
                      style={{
                        width: `${Math.max(2, group.evidence_coverage * 100)}%`,
                      }}
                    />
                  </div>
                  <strong>{pct(group.evidence_coverage)}</strong>
                </div>
                <div className="sc-bar-row">
                  <span>交接遗漏</span>
                  <div className="sc-bar-track">
                    <div
                      className="sc-bar-fill warn"
                      style={{
                        width: `${Math.max(2, group.handoff_omission_rate * 100)}%`,
                      }}
                    />
                  </div>
                  <strong>{pct(group.handoff_omission_rate)}</strong>
                </div>
                <div className="sc-bar-row">
                  <span>单案工具步数</span>
                  <div className="sc-bar-track">
                    <div
                      className="sc-bar-fill slate"
                      style={{
                        width: `${Math.max(2, (group.avg_tool_calls_per_case / maxTools) * 100)}%`,
                      }}
                    />
                  </div>
                  <strong>{group.avg_tool_calls_per_case.toFixed(2)} 步</strong>
                </div>
              </div>
              <p className="sc-bar-foot">
                TP {group.true_positives}/{group.gaps} · 误报{' '}
                {group.false_alarms}/{group.normal_opportunities} · 等待恢复{' '}
                {group.resumed_waits}/{group.waiting_runs}
              </p>
            </div>
          ))}
        </div>
      </div>

      <div className="sc-eval-panel">
        <div className="sc-eval-subhead">
          <h3>
            <FlaskConical size={16} /> 第二层：{l2.case_count} 例精编真实 LLM
            五组对比与消融（每例 1 目标 + {l2.distractors_per_case} 干扰项 ={' '}
            {l2.options_per_case} 选项）
          </h3>
          <span
            className={`badge ${l2.status === 'completed' ? 'green' : 'amber'}`}
          >
            {l2.status === 'completed'
              ? `实跑完成 · ${l2.model_name}`
              : '数据集与代码就绪 · 待配置 API 实跑'}
          </span>
        </div>
        {l2.groups.length > 0 ? (
          <div className="sc-table-wrap">
            <table className="sc-table">
              <thead>
                <tr>
                  <th>方法组</th>
                  <th>Recall</th>
                  <th>Precision</th>
                  <th>F1</th>
                  <th>误报率</th>
                  <th>证据覆盖</th>
                  <th>交接遗漏</th>
                  <th>失败作业</th>
                </tr>
              </thead>
              <tbody>
                {l2.groups.map((g) => (
                  <tr key={g.key}>
                    <td>
                      <strong>{g.label}</strong>
                    </td>
                    <td>{pct(g.gap_recall)}</td>
                    <td>{pct(g.gap_precision)}</td>
                    <td>{pct(g.gap_f1)}</td>
                    <td>{pct(g.false_alarm_rate)}</td>
                    <td>{pct(g.evidence_coverage)}</td>
                    <td>{pct(g.handoff_omission_rate)}</td>
                    <td>{g.failed_jobs}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="sc-pending-llm">
            <p>{l2.note}</p>
            <div className="sc-planned-pills">
              {l2.planned_groups.map((name) => (
                <span key={name} className="badge neutral">
                  {name}
                </span>
              ))}
            </div>
          </div>
        )}
      </div>

      <div className="sc-boundary-grid">
        {summary.failure_and_boundary_cases.map((item) => (
          <article key={item.id} className="sc-boundary-card">
            <span className="badge amber">
              <AlertTriangle size={12} /> &nbsp;{item.category}
            </span>
            <h3>{item.title}</h3>
            <p>{item.summary}</p>
            <small>
              <strong>工程对策：</strong>
              {item.mitigation}
            </small>
          </article>
        ))}
      </div>
    </section>
  );
}
