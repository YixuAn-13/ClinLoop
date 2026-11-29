import { ArrowRight, GitBranch, ShieldCheck } from 'lucide-react';

export default function ProjectOverview({ mode }: { mode: string }) {
  return (
    <main className="main-content project-overview">
      <div className="page-intro">
        <div>
          <h1>循程 ClinLoop</h1>
          <p>跨患者接续需要等待的临床事项。</p>
        </div>
        <span className="intro-mark">
          <GitBranch size={24} />
        </span>
      </div>
      <div className="disclaimer">
        <ShieldCheck size={17} />
        <span>仅使用合成数据 · 工程验证，不构成临床有效性证明。</span>
      </div>
      <section className="panel">
        <p className="environment-badge">
          <span />
          {mode}
        </p>
        <h2>检验结果可能在数小时后返回</h2>
        <p>
          这期间，医生可能转向其他患者或交班。循程记录原计划、负责人和要等待的检查。匹配的结果到达后，事项进入医生的跨患者列表，医生可打开原计划和本次结果，再决定怎样接续。
        </p>
        <h2>工作台演示</h2>
        <ol>
          <li>为两名合成患者提交查房计划，查看各自等待的检查。</li>
          <li>在一位患者的页面处理先到达的另一位患者结果。</li>
          <li>
            确认本次血培养结果，等待同一标本的药敏，再打开交接草稿核对跟进事项。
          </li>
        </ol>
        <p>
          记录按患者、就诊、检查标识和调查截止时间核对。事项详情可回到原始结果、医生响应与运行轨迹。
        </p>
        <p>
          脚本化决策按固定规则识别跟进事项。真实模型模式通过 HTTP
          从医生记录中选择已登记的跟进事项。结果匹配和事项恢复仍由服务端按已登记的等待条件执行。
        </p>
        <a className="button primary" href="?patient=P-1001">
          打开医生工作台 <ArrowRight size={17} />
        </a>
      </section>
    </main>
  );
}
