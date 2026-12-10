import { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  ArrowRight,
  CalendarClock,
  CircleCheck,
  ClipboardList,
  FileText,
  GitBranch,
  HeartPulse,
  Layers3,
  PanelLeftClose,
  RefreshCw,
  Search,
  ShieldCheck,
  Stethoscope,
  Timer,
  UserRound,
} from 'lucide-react';
import { api, ApiError } from './api/client';
import type { Clinician, ReviewResponse } from './api/types';
import { usePatientWorkflow, useResource } from './hooks/usePatientWorkflow';
import PatientTimeline from './components/PatientTimeline';
import OpenLoopsPanel from './components/OpenLoopsPanel';
import WorkflowGapsPanel from './components/WorkflowGapsPanel';
import AgentTracePanel from './components/AgentTracePanel';
import HandoffDraftPanel from './components/HandoffDraftPanel';
import EvidenceDrawer from './components/EvidenceDrawer';
import DemoDirectorBar from './components/DemoDirectorBar';
import DemoWorklist, { type WorkItem } from './components/DemoWorklist';
import ProjectOverview from './components/ProjectOverview';
import './workspace.css';

const getPatient = () =>
  new URLSearchParams(window.location.search).get('patient')?.trim() ||
  'P-1001';
const navigation = [
  { id: 'timeline', title: '患者时间线', icon: CalendarClock },
  { id: 'loops', title: '未闭环任务', icon: Layers3 },
  { id: 'gaps', title: '流程缺口', icon: Activity },
  { id: 'trace', title: 'Agent 运行轨迹', icon: GitBranch },
  { id: 'handoff', title: '交接草稿', icon: ClipboardList },
];

function Workspace({
  patient,
  actor,
  hours,
  setHours,
  workItem,
  refreshRevision,
}: {
  patient: string;
  actor: Clinician | null;
  hours: number;
  setHours: (hours: number) => void;
  workItem: WorkItem | null;
  refreshRevision: number;
}) {
  const { timeline, loops, findings } = usePatientWorkflow(patient, hours);
  const [encounter, setEncounter] = useState('');
  const [encounterSource, setEncounterSource] =
    useState('手动输入或从原始证据中选用');
  const [selectedTrace, setSelectedTrace] = useState('');
  const [evidence, setEvidence] = useState<{
    id: string;
    encounter?: string;
  } | null>(null);
  const reloadTimeline = timeline.retry;
  const reloadLoops = loops.retry;
  const reloadFindings = findings.retry;
  useEffect(() => {
    if (!workItem) return;
    setEncounter(workItem.encounter_id);
    setEncounterSource('已从所选事项的就诊中带入');
    setSelectedTrace(workItem.loop_id);
    setEvidence(null);
  }, [workItem]);
  useEffect(() => {
    if (!refreshRevision) return;
    reloadTimeline();
    reloadLoops();
    reloadFindings();
  }, [refreshRevision, reloadTimeline, reloadLoops, reloadFindings]);
  const selected = loops.data?.some((loop) => loop.loop_id === selectedTrace)
    ? selectedTrace
    : (loops.data?.[0]?.loop_id ?? '');
  const pending = findings.data?.filter(
    (item) => item.requires_review && item.review_status === 'PENDING_REVIEW',
  ).length;
  const active = loops.data?.filter(
    (loop) => !['RESOLVED', 'CANCELLED'].includes(loop.state),
  );
  function reviewed(response: ReviewResponse) {
    if (findings.data)
      findings.setData(
        findings.data.map((item) =>
          item.finding_id === response.finding_id
            ? {
                ...item,
                review_status: response.review_status,
                requires_review:
                  response.action === 'ACCEPT' ? false : item.requires_review,
              }
            : item,
        ),
      );
    loops.retry();
  }
  return (
    <>
      <div className="patient-banner">
        <div className="patient-avatar">
          <UserRound size={24} />
        </div>
        <div className="patient-heading">
          <p className="eyebrow">CURRENT WORKSPACE</p>
          <h2>
            患者 <span>{patient}</span>
          </h2>
          <p>合成病例 · 工作流连续性验证</p>
        </div>
        <div className="encounter-control">
          <label htmlFor="encounter">就诊 ID</label>
          <input
            id="encounter"
            value={encounter}
            onChange={(event) => {
              setEncounter(event.target.value);
              setEncounterSource('医生手动输入，请核对患者归属');
            }}
            placeholder="请确认当前患者的就诊 ID"
            aria-describedby="encounter-help"
          />
          <p id="encounter-help">{encounterSource}</p>
        </div>
        <button
          className="icon-button refresh-all"
          aria-label="刷新患者数据"
          onClick={() => {
            timeline.retry();
            loops.retry();
            findings.retry();
          }}
        >
          <RefreshCw size={18} />
        </button>
      </div>
      <div className="metrics">
        <div className="metric">
          <div className="metric-icon mint">
            <Layers3 size={19} />
          </div>
          <div>
            <p>未闭环任务</p>
            <strong>{active?.length ?? '—'}</strong>
          </div>
          <span className="metric-caption">持续追踪</span>
        </div>
        <div className="metric">
          <div className="metric-icon peach">
            <Activity size={19} />
          </div>
          <div>
            <p>待医生审核</p>
            <strong>{pending ?? '—'}</strong>
          </div>
          <span className="metric-caption">证据绑定</span>
        </div>
        <div className="metric">
          <div className="metric-icon blue">
            <Timer size={19} />
          </div>
          <div>
            <p>窗口内事件</p>
            <strong>{timeline.data?.entries.length ?? '—'}</strong>
          </div>
          <span className="metric-caption">最近 {hours} 小时</span>
        </div>
      </div>
      <div className="workflow-ribbon">
        <span>
          <CircleCheck size={15} />
          意图
        </span>
        <ArrowRight size={13} />
        <span>医嘱</span>
        <ArrowRight size={13} />
        <span>执行</span>
        <ArrowRight size={13} />
        <span>结果</span>
        <ArrowRight size={13} />
        <span>医生响应</span>
        <ArrowRight size={13} />
        <span>
          <FileText size={15} />
          交接
        </span>
        <small>每一步，都有据可循</small>
      </div>
      <div className="workspace-grid">
        <PatientTimeline
          resource={timeline}
          hours={hours}
          setHours={setHours}
        />
        <OpenLoopsPanel resource={loops} onTrace={setSelectedTrace} />
        <WorkflowGapsPanel
          resource={findings}
          actor={actor}
          onEvidence={(id) => setEvidence({ id })}
          onReviewed={reviewed}
        />
        <AgentTracePanel
          loops={loops}
          selected={selected}
          onSelect={setSelectedTrace}
        />
        <HandoffDraftPanel
          key={workItem?.encounter_id ?? ''}
          patient={patient}
          encounter={encounter}
          actor={actor}
          findings={findings}
          onFindings={findings.setData}
          onEvidence={(id, encounter) => setEvidence({ id, encounter })}
        />
      </div>
      {evidence && (
        <EvidenceDrawer
          key={evidence.id}
          id={evidence.id}
          patient={patient}
          encounter={evidence.encounter}
          onClose={() => setEvidence(null)}
          onEncounter={(id) => {
            setEncounter(id);
            setEncounterSource('已从当前患者的原始证据记录中选用');
            setEvidence(null);
          }}
        />
      )}
    </>
  );
}

const demoDoctor: Clinician = { actor_id: 'DR-001', role: 'PHYSICIAN' };

export default function App() {
  const [patient, setPatient] = useState(getPatient);
  const [patientInput, setPatientInput] = useState(patient);
  const [patientError, setPatientError] = useState('');
  const [hours, setHours] = useState(24);
  const [actorId, setActorId] = useState('');
  const [role, setRole] = useState<Clinician['role'] | ''>('');
  const [activeNav, setActiveNav] = useState('timeline');
  const [navOpen, setNavOpen] = useState(false);
  const [workItem, setWorkItem] = useState<WorkItem | null>(null);
  const [refreshRevision, setRefreshRevision] = useState(0);
  const demo = useResource(
    useCallback(async (signal: AbortSignal) => {
      try {
        return await api.getDemoStatus(signal);
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return null;
        throw error;
      }
    }, []),
  );
  const demoEnabled = demo.data?.enabled === true;
  const demoLabel = demoEnabled
    ? demo.data?.mode === 'http'
      ? `合成病例 · 真实模型${demo.data.model ? ` · ${demo.data.model}` : ''}`
      : '合成病例 · 脚本化决策'
    : demo.error
      ? '合成数据 · 演示状态未取得'
      : '合成数据 · 基础工作台';
  const actor: Clinician | null =
    actorId.trim() && role ? { actor_id: actorId.trim(), role } : null;
  const worklistViewer = actor ?? demoDoctor;
  useEffect(() => {
    const handlePop = () => {
      const id = getPatient();
      setPatient(id);
      setPatientInput(id);
      setPatientError('');
      if (id !== patient) setWorkItem(null);
    };
    window.addEventListener('popstate', handlePop);
    return () => window.removeEventListener('popstate', handlePop);
  }, [patient]);
  function loadPatient(event: React.FormEvent) {
    event.preventDefault();
    const id = patientInput.trim();
    if (!id) {
      setPatientError('请填写患者 ID');
      return;
    }
    setWorkItem(null);
    showPatient(id);
  }
  function showPatient(id: string) {
    setPatientError('');
    setPatient(id);
    setPatientInput(id);
    const url = new URL(window.location.href);
    url.searchParams.set('patient', id);
    window.history.replaceState(null, '', url);
  }
  function refreshWorkspace() {
    setRefreshRevision((value) => value + 1);
  }
  if (new URLSearchParams(window.location.search).get('view') === 'overview')
    return (
      <ProjectOverview mode={demo.loading ? '正在查询演示模式…' : demoLabel} />
    );
  return (
    <>
      <div id="console-shell" className="app-shell">
        <a className="skip-link" href="#main-content">
          跳到工作台内容
        </a>
        <aside className={`sidebar ${navOpen ? 'expanded' : ''}`}>
          <a className="brand" href="#main-content">
            <span className="brand-icon">
              <HeartPulse size={26} />
            </span>
            <span>
              临床闭环助手<small>ClinLoop · 任务跟踪与交接</small>
            </span>
          </a>
          <p className="nav-label">医生工作台</p>
          <nav aria-label="工作台导航">
            {(demoEnabled
              ? [
                  { id: 'worklist', title: '待我继续', icon: CircleCheck },
                  ...navigation,
                ]
              : navigation
            ).map(({ id, title, icon: Icon }) => (
              <a
                key={id}
                className={activeNav === id ? 'active' : ''}
                href={`#${id}`}
                aria-current={activeNav === id ? 'location' : undefined}
                onClick={() => {
                  setActiveNav(id);
                  setNavOpen(false);
                }}
              >
                <Icon size={19} />
                <span>{title}</span>
                {activeNav === id && <span className="nav-dot" />}
              </a>
            ))}
          </nav>
          <div className="sidebar-bottom">
            <ShieldCheck size={22} />
            <strong>证据先行，医生把关</strong>
            <p>追踪流程 · 保留来源 · 审核留痕</p>
            <span>
              ClinLoop MVP <span className="demo-tag">DEMO</span>
            </span>
          </div>
        </aside>
        <div className="main-area">
          <header className="topbar">
            <div className="breadcrumb">
              <button
                className="icon-button mobile-nav-button"
                aria-label="切换导航"
                aria-expanded={navOpen}
                onClick={() => setNavOpen(!navOpen)}
              >
                <PanelLeftClose size={19} />
              </button>
              <Stethoscope size={17} />
              <span>临床工作台</span>
              <span className="breadcrumb-slash">/</span>
              <strong>连续性总览</strong>
            </div>
            <div className="demo-header-actions">
              <a href="?view=overview" className="button secondary small">
                课程展示站
              </a>
              <span className="environment-badge">
                <span />
                {demoLabel}
              </span>
            </div>
          </header>
          <main id="main-content" className="main-content">
            <div className="page-intro">
              <div>
                <p className="eyebrow">CLINICAL CONTINUITY CONSOLE</p>
                <h1>每一项临床意图，都有下文。</h1>
                <p>追踪未闭环任务，核对证据，让每一次交接清晰可续。</p>
              </div>
              <span className="intro-mark">
                <GitBranch size={24} />
              </span>
            </div>
            <div className="disclaimer">
              <ShieldCheck size={17} />
              <span>
                仅使用合成数据 ·
                工程验证，不构成临床有效性证明。请由医生核验事实与待办。
              </span>
            </div>
            <div className="workspace-controls">
              <form className="patient-search" onSubmit={loadPatient}>
                <label htmlFor="patient">患者 ID</label>
                <div>
                  <Search size={17} />
                  <input
                    id="patient"
                    value={patientInput}
                    onChange={(event) => setPatientInput(event.target.value)}
                    placeholder="输入患者 ID"
                    aria-invalid={!!patientError}
                    aria-describedby={
                      patientError ? 'patient-error' : undefined
                    }
                  />
                  <button className="button primary" type="submit">
                    加载患者
                  </button>
                </div>
                {patientError && (
                  <p id="patient-error" className="error-text" role="alert">
                    {patientError}
                  </p>
                )}
              </form>
              <fieldset className="identity-controls">
                <legend>
                  临床身份 <span>{actor ? '已填写' : '写操作前请填写'}</span>
                </legend>
                <div>
                  <label htmlFor="actor-id">
                    医生 ID
                    <input
                      id="actor-id"
                      value={actorId}
                      onChange={(event) => {
                        setActorId(event.target.value);
                        setWorkItem(null);
                      }}
                      placeholder="请填写医生标识"
                      autoComplete="off"
                    />
                  </label>
                  <label htmlFor="actor-role">
                    临床角色
                    <select
                      id="actor-role"
                      value={role}
                      onChange={(event) => {
                        setRole(event.target.value as Clinician['role'] | '');
                        setWorkItem(null);
                      }}
                    >
                      <option value="">请选择角色</option>
                      <option value="PHYSICIAN">医生 · PHYSICIAN</option>
                      <option value="CLINICIAN">临床人员 · CLINICIAN</option>
                    </select>
                  </label>
                </div>
                <p>演示身份用于审计归属；生产环境需接入认证。</p>
                {demoEnabled && !actor && (
                  <button
                    className="text-button"
                    type="button"
                    onClick={() => {
                      setActorId(demoDoctor.actor_id);
                      setRole(demoDoctor.role);
                    }}
                  >
                    填入演示医生
                  </button>
                )}
              </fieldset>
            </div>
            {demo.error && (
              <p className="error-text demo-list-note" role="alert">
                演示状态查询失败 · {demo.error}{' '}
                <button className="text-button" onClick={demo.retry}>
                  重试查询演示状态
                </button>
              </p>
            )}
            {demoEnabled && (
              <DemoDirectorBar
                viewer={worklistViewer}
                onUpdated={refreshWorkspace}
              />
            )}
            {demoEnabled && (
              <DemoWorklist
                key={JSON.stringify([
                  worklistViewer.actor_id,
                  worklistViewer.role,
                ])}
                viewer={worklistViewer}
                actor={actor}
                selected={workItem}
                onOpen={(item) => {
                  showPatient(item.patient_id);
                  setWorkItem(item);
                  refreshWorkspace();
                }}
                onConfirmed={refreshWorkspace}
                onTrace={() => {
                  setActiveNav('trace');
                  refreshWorkspace();
                }}
              />
            )}
            <Workspace
              key={patient}
              patient={patient}
              actor={actor}
              hours={hours}
              setHours={setHours}
              workItem={workItem}
              refreshRevision={refreshRevision}
            />
            <footer className="page-footer">
              <span>临床闭环助手 · ClinLoop（厦门大学《学科实践（三）》）</span>
              <span>合成数据 · 证据可追溯 · 医生审核</span>
            </footer>
          </main>
        </div>
      </div>
    </>
  );
}
