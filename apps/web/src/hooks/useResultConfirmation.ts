import { useEffect, useRef, useState } from 'react';
import { api, ApiError } from '../api/client';
import type {
  Clinician,
  DemoAcknowledgement,
  EventProcessing,
  ReadyItem,
} from '../api/types';

export interface PendingAcknowledgement {
  note: DemoAcknowledgement;
  accepted: boolean;
}

type Confirmation =
  | { status: 'idle' | 'pending' | 'done' }
  | { status: 'failed' | 'retry'; error: string };

export const resultKey = (item: ReadyItem) =>
  JSON.stringify([item.loop_id, item.result_event_id]);

function buildNote(item: ReadyItem, actor: Clinician): DemoAcknowledgement {
  const id = crypto.randomUUID();
  const timestamp = new Date().toISOString();
  return {
    event_id: `EVT-DEMO-${id}`,
    patient_id: item.patient_id,
    encounter_id: item.encounter_id,
    event_type: 'PROGRESS_NOTE_CREATED',
    event_time: timestamp,
    source_time: timestamp,
    payload_ref: `NOTE-DEMO-${id}`,
    actor,
    payload: {
      text: item.next_item_key
        ? '已确认本次结果，继续等待同一标本的药敏结果。'
        : '已确认本次结果。',
      loop_id: item.loop_id,
      acknowledges_event_id: item.result_event_id,
      ...(item.next_item_key
        ? {
            next_item_key: item.next_item_key,
            next_goal: '等待本次药敏结果',
          }
        : {}),
    },
  };
}

function waitToPoll(signal: AbortSignal) {
  return new Promise<void>((resolve) => {
    const done = () => {
      window.clearTimeout(timer);
      signal.removeEventListener('abort', done);
      resolve();
    };
    const timer = window.setTimeout(done, 600);
    signal.addEventListener('abort', done, { once: true });
  });
}

export function useResultConfirmation(
  actor: Clinician | null,
  attempts: Map<string, PendingAcknowledgement>,
  onDone: () => void,
) {
  const [state, setState] = useState<Confirmation>({ status: 'idle' });
  const active = useRef<AbortController | null>(null);
  useEffect(
    () => () => {
      active.current?.abort();
      active.current = null;
    },
    [],
  );

  async function confirm(item: ReadyItem) {
    if (!actor || active.current) return;
    const controller = new AbortController();
    const { signal } = controller;
    active.current = controller;
    setState({ status: 'pending' });
    const key = resultKey(item);
    let eventId: string | undefined;
    const timeout = window.setTimeout(() => {
      if (active.current !== controller) return;
      controller.abort();
      active.current = null;
      setState({
        status: 'retry',
        error: `等待处理超时，请重试检查同一条确认。${eventId ? ` 事件 ${eventId}` : ''}`,
      });
    }, 25000);
    signal.addEventListener('abort', () => window.clearTimeout(timeout), {
      once: true,
    });
    try {
      const pending = attempts.get(key) ?? {
        note: buildNote(item, actor),
        accepted: false,
      };
      attempts.set(key, pending);
      eventId = pending.note.event_id;
      let conflict: ApiError | undefined;
      if (!pending.accepted) {
        try {
          const receipt = await api.submitAcknowledgement(
            pending.note,
            actor,
            signal,
          );
          if (!receipt.accepted || receipt.event_id !== eventId)
            throw new Error('确认回执与提交的事件不匹配');
          pending.accepted = true;
        } catch (error) {
          if (!(error instanceof ApiError && error.status === 409)) throw error;
          conflict = error;
        }
      }

      while (!signal.aborted) {
        const job: EventProcessing = await api
          .getEventProcessing(eventId, actor, signal)
          .catch((error: unknown) => {
            if (conflict && error instanceof ApiError && error.status === 404)
              throw conflict;
            throw error;
          });
        if (signal.aborted) return;
        if (job.event_id !== eventId)
          throw new Error('处理状态与提交的事件不匹配');
        pending.accepted = true;
        if (job.status === 'FAILED' || job.diagnostic) {
          attempts.delete(key);
          setState({
            status: 'failed',
            error: `确认处理失败 · ${job.last_error || job.diagnostic || '未提供失败原因'} · 事件 ${eventId}`,
          });
          return;
        }
        if (job.status === 'DONE') {
          attempts.delete(key);
          setState({ status: 'done' });
          onDone();
          return;
        }
        await waitToPoll(signal);
      }
    } catch (error) {
      if (!signal.aborted) {
        setState({
          status: 'retry',
          error: `无法确认处理状态 · ${error instanceof Error ? error.message : '请重试'}`,
        });
      }
    } finally {
      window.clearTimeout(timeout);
      if (active.current === controller) active.current = null;
    }
  }

  return { state, confirm };
}
