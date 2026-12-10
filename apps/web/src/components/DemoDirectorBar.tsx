import { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Circle,
  Loader2,
  Play,
  RotateCcw,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { api, ApiError } from '../api/client';
import type { Clinician, ScenarioState } from '../api/types';

const POLL_INTERVAL_MS = 450;
const POLL_TIMEOUT_MS = 15_000;

const STEP_NOTES: Record<number, string> = {
  0: '空白双患者演示库已就绪，点击「推进下一步」开始 7 步临床闭环演示。',
  1: '两位合成患者（P-1001 血培养 / P-1002 尿培养）的查房计划、医嘱与标本采集已入库。',
  2: '患者 B（P-1002）的尿培养结果率先到达，跨患者待继续列表提醒 B，A 继续静默等待。',
  3: '患者 A 的其他标本结果到达，作用域精确隔离，未误唤醒原血培养待办。',
  4: '患者 A 血培养阳性结果到达，重复提交拦截返回 HTTP 409，动态调查器追查医嘱链。',
  5: '模拟医生确认 A 的血培养结果，系统自动建立同一标本的药敏结果二次等待。',
  6: '药敏结果到达触发二次恢复，轨迹完整串联原计划、两次运行与原始证据。',
  7: '患者 A 交接草稿已生成，请在下方「交接草稿」面板人工核对来源并点击封存。',
};

export default function DemoDirectorBar({
  viewer,
  onUpdated,
  pollIntervalMs = POLL_INTERVAL_MS,
  pollTimeoutMs = POLL_TIMEOUT_MS,
}: {
  viewer: Clinician;
  onUpdated: () => void;
  pollIntervalMs?: number;
  pollTimeoutMs?: number;
}) {
  const [state, setState] = useState<ScenarioState | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const [busy, setBusy] = useState<'step' | 'reset' | null>(null);
  const [statusMessage, setStatusMessage] = useState('');
  const [errorMessage, setErrorMessage] = useState('');
  const [duplicateStatus, setDuplicateStatus] = useState<number | null>(null);
  const [handoffId, setHandoffId] = useState<string | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    const controller = new AbortController();
    api
      .getDemoScenarioState(controller.signal)
      .then((loaded) => {
        if (!mounted.current) return;
        setState(loaded);
      })
      .catch((error) => {
        if (!mounted.current || controller.signal.aborted) return;
        if (error instanceof ApiError && error.status === 404) {
          setUnavailable(true);
          return;
        }
        // Gracefully hide if scenario control endpoint is absent in older builds
        setUnavailable(true);
      });
    return () => {
      mounted.current = false;
      controller.abort();
    };
  }, []);

  const waitForStepDone = useCallback(
    async (targetStep: number, eventIds: string[]): Promise<ScenarioState> => {
      const deadline = Date.now() + pollTimeoutMs;
      while (Date.now() < deadline) {
        const latest = await api.getDemoScenarioState();
        const stepInfo = latest.steps.find((item) => item.index === targetStep);
        if (stepInfo?.status === 'DONE' || latest.current_step >= targetStep) {
          return latest;
        }
        if (stepInfo?.status === 'FAILED') {
          throw new Error(
            `第 ${targetStep} 步后台作业执行失败，请检查 Worker 日志`,
          );
        }
        for (const eventId of eventIds) {
          try {
            const proc = await api.getEventProcessing(
              eventId,
              viewer,
              new AbortController().signal,
            );
            if (proc.status === 'FAILED') {
              throw new Error(
                `事件 ${eventId} 处理失败：${proc.last_error || 'EVENT_PROCESSING_FAILED'}`,
              );
            }
          } catch (err) {
            if (err instanceof Error && err.message.startsWith('事件 ')) {
              throw err;
            }
          }
        }
        await new Promise((resolve) => setTimeout(resolve, pollIntervalMs));
      }
      throw new Error(
        '后台 Worker 处理超时（15 秒），请确认 Worker 正在运行后重试',
      );
    },
    [pollIntervalMs, pollTimeoutMs, viewer],
  );

  async function handleNextStep() {
    if (!state || busy || state.current_step >= state.total_steps) return;
    setBusy('step');
    setErrorMessage('');
    setStatusMessage(
      `正在推进第 ${state.current_step + 1} / ${state.total_steps} 步…`,
    );
    try {
      const response = await api.stepDemoScenario();
      if (!mounted.current) return;
      setState(response.state);
      if (response.duplicate_check_status) {
        setDuplicateStatus(response.duplicate_check_status);
      }
      if (response.handoff_id) {
        setHandoffId(response.handoff_id);
      }
      const stepDone =
        response.state.steps.find((item) => item.index === response.step)
          ?.status === 'DONE';
      const settled = stepDone
        ? response.state
        : await waitForStepDone(response.step, response.event_ids);
      if (!mounted.current) return;
      setState(settled);
      setStatusMessage(`已完成第 ${response.step} 步：${response.summary}`);
      onUpdated();
    } catch (error) {
      if (!mounted.current) return;
      setErrorMessage(
        error instanceof Error ? error.message : '推进演示步骤失败，请重试',
      );
      setStatusMessage('');
    } finally {
      if (mounted.current) setBusy(null);
    }
  }

  async function handleReset() {
    if (busy) return;
    setBusy('reset');
    setErrorMessage('');
    setStatusMessage('正在重置合成演示库…');
    try {
      const fresh = await api.resetDemoScenario();
      if (!mounted.current) return;
      setState(fresh);
      setDuplicateStatus(null);
      setHandoffId(null);
      setStatusMessage('演示库已重置至第 0 步，可重新开始 7 步演练。');
      onUpdated();
    } catch (error) {
      if (!mounted.current) return;
      setErrorMessage(
        error instanceof Error
          ? error.message
          : '重置演示失败，请检查当前库是否为演示库',
      );
      setStatusMessage('');
    } finally {
      if (mounted.current) setBusy(null);
    }
  }

  if (unavailable || !state) return null;

  const completed = state.current_step >= state.total_steps;
  const caption =
    statusMessage || STEP_NOTES[state.current_step] || STEP_NOTES[0];

  return (
    <section className="director-bar" aria-label="课堂演示导演控制栏">
      <div className="director-top">
        <div className="director-title">
          <span className="director-pill">
            <Sparkles size={14} />
            课堂演示导演栏
          </span>
          <strong>
            进度 {state.current_step} / {state.total_steps}
          </strong>
          {duplicateStatus === 409 && (
            <span className="badge green">
              <ShieldCheck size={12} /> 重复事件拦截 HTTP 409
            </span>
          )}
          {handoffId && (
            <a href="#handoff" className="badge amber">
              交接草稿 {handoffId} 待封存 →
            </a>
          )}
        </div>
        <div className="director-actions">
          <button
            type="button"
            className="button primary small"
            disabled={busy !== null || completed}
            onClick={handleNextStep}
          >
            {busy === 'step' ? (
              <>
                <Loader2 size={14} className="spin" /> Worker 处理中…
              </>
            ) : completed ? (
              <>
                <CheckCircle2 size={14} /> 7 步已全部完成
              </>
            ) : (
              <>
                <Play size={14} /> 推进下一步（第 {state.current_step + 1} 步）
              </>
            )}
          </button>
          <button
            type="button"
            className="button secondary small"
            disabled={busy !== null}
            onClick={handleReset}
          >
            {busy === 'reset' ? (
              <Loader2 size={14} className="spin" />
            ) : (
              <RotateCcw size={14} />
            )}
            重置演示
          </button>
        </div>
      </div>

      <ol className="director-steps">
        {state.steps.map((step) => {
          const isCurrent = step.index === state.current_step + 1 && !completed;
          return (
            <li
              key={step.index}
              className={`director-step ${step.status.toLowerCase()} ${isCurrent ? 'next' : ''}`}
              title={step.title}
            >
              <span className="director-step-icon">
                {step.status === 'DONE' ? (
                  <CheckCircle2 size={14} />
                ) : step.status === 'FAILED' ? (
                  <AlertTriangle size={14} />
                ) : (
                  <Circle size={13} />
                )}
              </span>
              <span className="director-step-num">{step.index}</span>
              <span className="director-step-label">{step.title}</span>
            </li>
          );
        })}
      </ol>

      <p className="director-caption">{caption}</p>
      {errorMessage && (
        <p className="director-error" role="alert">
          <AlertTriangle size={14} />
          <span>{errorMessage}</span>
        </p>
      )}
    </section>
  );
}
