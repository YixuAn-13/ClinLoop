import { useCallback, useEffect, useRef, useState } from 'react';
import { ArrowUpRight } from 'lucide-react';
import { api } from '../api/client';
import type { Clinician, ReadyItem, WaitingItem } from '../api/types';
import { useResource } from '../hooks/usePatientWorkflow';
import {
  resultKey,
  useResultConfirmation,
  type PendingAcknowledgement,
} from '../hooks/useResultConfirmation';
import EvidenceDrawer from './EvidenceDrawer';
import { Badge, formatTime, ResourceState, Section } from './shared';

export type WorkItem = WaitingItem | ReadyItem;
const isReady = (item: WorkItem): item is ReadyItem =>
  'result_event_id' in item;
const actionLabel = (item: ReadyItem) =>
  item.next_item_key ? '确认并等待药敏' : '确认结果';

function WorkItemDetail({
  item,
  actor,
  current,
  attempts,
  onConfirmed,
  onTrace,
}: {
  item: WorkItem;
  actor: Clinician;
  current: boolean;
  attempts: Map<string, PendingAcknowledgement>;
  onConfirmed: () => void;
  onTrace: () => void;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus(), []);
  const [source, setSource] = useState<{ id: string; eventId?: string }>();
  const detail = useResource(
    useCallback(
      async (signal: AbortSignal) => {
        const result = await api.getLoop(item.loop_id, signal);
        if (
          result.loop.loop_id !== item.loop_id ||
          result.loop.intent_id !== item.intent_id ||
          result.loop.owner !== actor.actor_id
        )
          throw new Error('任务详情与所选事项或医生不匹配');
        return result;
      },
      [actor.actor_id, item.intent_id, item.loop_id],
    ),
  );
  const { state, confirm } = useResultConfirmation(
    actor,
    attempts,
    onConfirmed,
  );
  const ready = isReady(item) ? item : null;
  const actionReady =
    current &&
    detail.data?.loop.state === 'RESULT_AVAILABLE' &&
    detail.data.evidence.some(
      (record) => record.evidence_id === ready?.result_evidence_id,
    );
  const canConfirm =
    (actionReady || state.status === 'retry') &&
    state.status !== 'pending' &&
    state.status !== 'done';
  return (
    <section
      className="panel demo-worklist"
      aria-labelledby="work-item-heading"
    >
      <header className="panel-header">
        <h2 id="work-item-heading" ref={heading} tabIndex={-1}>
          事项详情
        </h2>
        <a className="button secondary small" href="#trace" onClick={onTrace}>
          查看运行轨迹 <ArrowUpRight size={15} />
        </a>
      </header>
      <p className="meta">
        患者 {item.patient_id} · 就诊 {item.encounter_id} · 事项 {item.item_key}
      </p>
      <h3>{item.goal}</h3>
      <dl className="compact-dl demo-details">
        <div>
          <dt>原计划</dt>
          <dd>
            {item.plan_text ||
              detail.data?.intent?.text ||
              '暂未提供原计划文本'}
          </dd>
        </div>
        <div>
          <dt>{ready ? '本次结果' : '当前状态'}</dt>
          <dd>{ready?.result_summary ?? '正在等待匹配的检查结果'}</dd>
        </div>
      </dl>
      <ResourceState
        resource={detail}
        empty="暂无事项详情"
        isEmpty={!detail.data}
      />
      <div className="actions demo-detail-actions">
        {ready && (
          <button
            className="button secondary small"
            onClick={() =>
              setSource({
                id: ready.result_evidence_id,
                eventId: ready.result_event_id,
              })
            }
          >
            查看原始结果
          </button>
        )}
        {detail.data?.evidence
          .filter((record) => record.evidence_id !== ready?.result_evidence_id)
          .map((record) => (
            <button
              className="evidence-link"
              key={record.evidence_id}
              onClick={() => setSource({ id: record.evidence_id })}
            >
              {record.claim}
            </button>
          ))}
      </div>
      {ready && (
        <div className="demo-confirmation">
          {ready.next_item_key && (
            <p className="panel-note">确认后继续等待 {ready.next_item_key}</p>
          )}
          <button
            className="button primary"
            disabled={!canConfirm}
            onClick={() => void confirm(ready)}
          >
            {state.status === 'failed'
              ? '重新提交确认'
              : state.status === 'retry'
                ? '重试确认'
                : actionLabel(ready)}
          </button>
          {state.status === 'pending' && <p role="status">正在等待处理…</p>}
          {state.status === 'done' && (
            <p className="success-text" role="status">
              {ready.next_item_key
                ? '已确认，继续等待药敏结果。'
                : '已确认本次结果。'}
            </p>
          )}
          {'error' in state && (
            <p className="error-text" role="alert">
              {state.error}
            </p>
          )}
          {!current && state.status === 'idle' && (
            <p className="panel-note">
              这条结果当前已不在待继续列表，请核对任务状态。
            </p>
          )}
          {current &&
            detail.data &&
            !actionReady &&
            state.status === 'idle' && (
              <p className="panel-note">
                当前任务状态或证据关联已变化，请重新选择事项。
              </p>
            )}
        </div>
      )}
      {source && (
        <EvidenceDrawer
          key={source.id}
          id={source.id}
          patient={item.patient_id}
          encounter={item.encounter_id}
          sourceEventId={source.eventId}
          onClose={() => setSource(undefined)}
        />
      )}
    </section>
  );
}

export default function DemoWorklist({
  actor,
  selected,
  onOpen,
  onConfirmed,
  onTrace,
}: {
  actor: Clinician | null;
  selected: WorkItem | null;
  onOpen: (item: WorkItem) => void;
  onConfirmed: () => void;
  onTrace: () => void;
}) {
  const [snapshot, setSnapshot] = useState<{
    ready: ReadyItem[];
    waiting: WaitingItem[];
  }>();
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const attempts = useRef(new Map<string, PendingAcknowledgement>());
  const actorId = actor?.actor_id;
  const role = actor?.role;
  useEffect(() => {
    if (!actorId || !role) return;
    const controller = new AbortController();
    const { signal } = controller;
    const identity = { actor_id: actorId, role };
    let running = false;
    async function poll() {
      if (running) return;
      running = true;
      try {
        const [ready, waiting] = await Promise.allSettled([
          api.listReady(identity, signal),
          api.listWaiting(identity, signal),
        ]);
        if (signal.aborted) return;
        if (ready.status === 'rejected') throw ready.reason;
        if (waiting.status === 'rejected') throw waiting.reason;
        setSnapshot({ ready: ready.value, waiting: waiting.value });
        setError('');
      } catch (error) {
        if (!signal.aborted)
          setError(error instanceof Error ? error.message : '请稍后再试');
      } finally {
        running = false;
      }
    }
    void poll();
    const timer = window.setInterval(() => void poll(), 2000);
    return () => {
      window.clearInterval(timer);
      controller.abort();
    };
  }, [actorId, role, revision]);

  const ready = snapshot?.ready ?? [];
  const waiting = snapshot?.waiting ?? [];
  const current =
    selected &&
    (isReady(selected)
      ? ready.find((item) => resultKey(item) === resultKey(selected))
      : [...ready, ...waiting].find(
          (item) => item.loop_id === selected.loop_id,
        ));
  const item = current || selected;
  return (
    <>
      <Section id="worklist" title="待我继续" english="CROSS-PATIENT WORKLIST">
        {!actor ? (
          <p className="panel-note">
            填写医生 ID 并选择临床角色后查看跨患者事项。
          </p>
        ) : (
          <>
            {error && (
              <p className="error-text demo-list-note" role="alert">
                列表更新失败 · {error}
                {snapshot && ' · 保留上次取得的事项'}
              </p>
            )}
            {!snapshot && !error && (
              <p className="panel-note" role="status">
                正在加载事项…
              </p>
            )}
            {snapshot && (
              <div className="demo-worklist-columns">
                <div>
                  <h3>结果已返回</h3>
                  {ready.length === 0 && (
                    <p className="panel-note">暂无待继续事项</p>
                  )}
                  <div className="loop-list">
                    {ready.map((entry) => (
                      <article className="loop-card" key={resultKey(entry)}>
                        <p className="meta">
                          患者 {entry.patient_id} · 就诊 {entry.encounter_id}
                        </p>
                        <h3>{entry.goal}</h3>
                        <p className="panel-note">
                          原计划 · {entry.plan_text || '暂无文本'}
                        </p>
                        <p>新结果 · {entry.result_summary}</p>
                        <footer>
                          <span className="meta">
                            {formatTime(entry.ready_at)} · {actionLabel(entry)}
                          </span>
                          <button
                            className="text-button"
                            onClick={() => onOpen(entry)}
                          >
                            查看事项 <ArrowUpRight size={14} />
                          </button>
                        </footer>
                      </article>
                    ))}
                  </div>
                </div>
                <div>
                  <h3>等待结果</h3>
                  {waiting.length === 0 && (
                    <p className="panel-note">暂无等待事项</p>
                  )}
                  <div className="loop-list">
                    {waiting.map((entry) => (
                      <article className="loop-card" key={entry.loop_id}>
                        <p className="meta">
                          患者 {entry.patient_id} · 就诊 {entry.encounter_id}
                        </p>
                        <h3>{entry.goal}</h3>
                        <p className="panel-note">
                          原计划 · {entry.plan_text || '暂无文本'}
                        </p>
                        <footer>
                          <Badge value="WAITING_EVENT" />
                          <button
                            className="text-button"
                            onClick={() => onOpen(entry)}
                          >
                            查看等待 <ArrowUpRight size={14} />
                          </button>
                        </footer>
                      </article>
                    ))}
                  </div>
                </div>
              </div>
            )}
          </>
        )}
      </Section>
      {actor && item && (
        <WorkItemDetail
          key={isReady(item) ? resultKey(item) : item.loop_id}
          item={item}
          actor={actor}
          current={!!current}
          attempts={attempts.current}
          onConfirmed={() => {
            setRevision((value) => value + 1);
            onConfirmed();
          }}
          onTrace={onTrace}
        />
      )}
    </>
  );
}
