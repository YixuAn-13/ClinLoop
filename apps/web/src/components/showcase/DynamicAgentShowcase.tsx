import { CheckCircle2, GitBranch, Search } from 'lucide-react';
import type { DynamicPathShowcase } from './types';

export function DynamicAgentShowcase({
  paths,
}: {
  paths: DynamicPathShowcase[];
}) {
  return (
    <section id="dynamic-agent" className="sc-section">
      <div className="sc-section-head">
        <p className="eyebrow">BOUNDED DYNAMIC INVESTIGATION</p>
        <h2>动态多步工具调查：两条真实分支轨迹对比</h2>
        <p>
          区别于固定顺序查表的工作流，V2.0 动态调查器（≤6 步 / 30 秒预算）
          会根据工具返回的真实观察动态决定「提前终止」或「追查上游医嘱链」，且所有结论强校验原始事件
          ID。
        </p>
      </div>

      <div className="sc-paths-grid">
        {paths.map((path) => {
          const confirmed = path.outcome === 'CONFIRMED';
          return (
            <article
              key={path.id}
              className={`sc-path-card ${confirmed ? 'confirmed' : 'followup'}`}
            >
              <header className="sc-path-header">
                <span className={`badge ${confirmed ? 'green' : 'amber'}`}>
                  {confirmed ? (
                    <CheckCircle2 size={12} />
                  ) : (
                    <GitBranch size={12} />
                  )}
                  &nbsp;{path.outcome}
                </span>
                <h3>{path.title}</h3>
                <p>{path.trigger}</p>
              </header>
              <ol className="sc-path-steps">
                {path.steps.map((step) => (
                  <li key={step.step}>
                    <span className="sc-step-num">{step.step}</span>
                    <div className="sc-step-body">
                      <div className="sc-step-top">
                        <strong>{step.kind}</strong>
                        <code>
                          <Search size={11} /> {step.tool}
                        </code>
                      </div>
                      <p>{step.reason}</p>
                      <small>{step.result}</small>
                    </div>
                  </li>
                ))}
              </ol>
            </article>
          );
        })}
      </div>
    </section>
  );
}
