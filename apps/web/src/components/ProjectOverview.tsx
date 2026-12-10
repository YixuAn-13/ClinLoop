import { ArrowRight, HeartPulse } from 'lucide-react';
import rawSummary from '../data/evalSummary.json';
import { ArchitectureSection } from './showcase/ArchitectureSection';
import { DynamicAgentShowcase } from './showcase/DynamicAgentShowcase';
import { EvalDashboard } from './showcase/EvalDashboard';
import { HeroOverview } from './showcase/HeroOverview';
import { McpExtensionSection } from './showcase/McpExtensionSection';
import { TeamSection } from './showcase/TeamSection';
import type { EvalSummary } from './showcase/types';

const summary = rawSummary as EvalSummary;

const NAV_LINKS = [
  { href: '#overview', label: '项目总览' },
  { href: '#architecture', label: '系统架构' },
  { href: '#dynamic-agent', label: '动态 Agent' },
  { href: '#eval', label: '对比与消融' },
  { href: '#mcp-extension', label: 'MCP 扩展' },
  { href: '#team', label: '分工与复现' },
];

export default function ProjectOverview({ mode }: { mode: string }) {
  return (
    <div className="sc-shell">
      <header className="sc-navbar">
        <div className="sc-navbar-inner">
          <a className="sc-brand" href="#overview">
            <span className="sc-brand-icon">
              <HeartPulse size={20} />
            </span>
            <span>
              临床闭环助手<small>ClinLoop · V2.0</small>
            </span>
          </a>
          <nav className="sc-nav-links" aria-label="作品展示导航">
            {NAV_LINKS.map((item) => (
              <a key={item.href} href={item.href}>
                {item.label}
              </a>
            ))}
          </nav>
          <a className="button primary small" href="?patient=P-1001">
            进入工作台 Demo <ArrowRight size={14} />
          </a>
        </div>
      </header>

      <main className="sc-container">
        <HeroOverview mode={mode} summary={summary} />
        <ArchitectureSection />
        <DynamicAgentShowcase paths={summary.dynamic_paths_showcase} />
        <EvalDashboard summary={summary} />
        <McpExtensionSection />
        <TeamSection />
      </main>

      <footer className="sc-footer">
        <div className="sc-container sc-footer-inner">
          <span>
            临床闭环助手（ClinLoop）· 厦门大学《学科实践（三）》期末大作业 V2.0
          </span>
          <span>
            仅使用合成病例 · 证据可追溯 · Deterministic Guard + 医生在环
          </span>
        </div>
      </footer>
    </div>
  );
}
