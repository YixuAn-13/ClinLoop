import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import App from './App';
import { evidence, loop, runs, source, timestamp } from './test/fixtures';
import { json, serve, type Handler } from './test/server';

it('offers a separate project overview with the current mode and a link back to the workbench', async () => {
  window.history.replaceState(null, '', '/?view=overview');
  demo();
  render(<App />);
  expect(
    await screen.findByRole('heading', { name: '临床闭环助手 ClinLoop' }),
  ).toBeVisible();
  expect(await screen.findByText('合成病例 · 脚本化决策')).toBeVisible();
  expect(
    screen.getByRole('link', { name: /进入交互医生工作台 Demo/ }),
  ).toHaveAttribute('href', '?patient=P-1001');
  expect(screen.getByRole('heading', { name: /对比与消融实验/ })).toBeVisible();
  expect(
    screen.getByRole('heading', {
      name: /官方 MCP 只读工具服务与开源宿主扩展包/,
    }),
  ).toBeVisible();
});

const waitingA = {
  patient_id: 'P-1001',
  encounter_id: 'ENC-2001',
  loop_id: 'LOOP-A',
  intent_id: 'INT-A',
  goal: '跟进血培养',
  item_key: 'SPEC-3001:BLOOD_CULTURE',
  plan_text: '等待本次血培养',
};
const readyA = {
  ...waitingA,
  plan_event_id: 'PLAN-A',
  result_event_id: 'RESULT-A',
  result_evidence_id: 'EVIDENCE-A',
  result_summary: '本次血培养结果已返回',
  next_item_key: 'SPEC-3001:SUSCEPTIBILITY',
  ready_at: timestamp,
};
const readyB: Omit<typeof readyA, 'next_item_key'> & {
  next_item_key: string | null;
} = {
  ...readyA,
  patient_id: 'P-1002',
  encounter_id: 'ENC-2002',
  loop_id: 'LOOP-B',
  intent_id: 'INT-B',
  goal: '跟进尿培养',
  item_key: 'SPEC-3002:URINE_CULTURE',
  plan_text: '等待本次尿培养',
  plan_event_id: 'PLAN-B',
  result_event_id: 'RESULT-B',
  result_evidence_id: 'EVIDENCE-B',
  result_summary: '本次尿培养结果已返回',
  next_item_key: null,
};

function demo(ready = readyB, extra?: Handler) {
  const summary = {
    ...loop,
    loop_id: ready.loop_id,
    intent_id: ready.intent_id,
    state: 'RESULT_AVAILABLE',
    owner: 'DR-001',
  };
  const resultEvidence = {
    ...evidence,
    evidence_id: ready.result_evidence_id,
    source_type: 'LABS',
    source_id: ready.result_event_id,
  };
  return serve((request) => {
    const override = extra?.(request);
    if (override) return override;
    const path = request.url.pathname;
    if (path.endsWith('/demo/status'))
      return json({ enabled: true, mode: 'scripted', model: null });
    if (path.endsWith('/worklist/waiting'))
      return json(ready === readyA ? [] : [waitingA]);
    if (path.endsWith('/worklist')) return json([ready]);
    if (path.endsWith(`/patients/${ready.patient_id}/loops`))
      return json([summary]);
    if (path.endsWith(`/loops/${ready.loop_id}`))
      return json({
        loop: summary,
        intent: {
          intent_id: ready.intent_id,
          intent_type: 'FOLLOW_RESULT',
          text: ready.plan_text,
          expected_evidence: [ready.item_key],
          requires_clinician_review: false,
        },
        evidence: [resultEvidence],
        findings: [],
      });
    if (path.endsWith(`/loops/${ready.loop_id}/trace`))
      return json([{ ...runs[0], loop_id: ready.loop_id, run_id: 'DEMO-RUN' }]);
    if (path.endsWith(`/evidence/${ready.result_evidence_id}`))
      return json(resultEvidence);
    if (path.endsWith(`/evidence/${ready.result_evidence_id}/source`))
      return json({
        ...source,
        patient_id: ready.patient_id,
        encounter_id: ready.encounter_id,
        event_id: ready.result_event_id,
        payload: { text: '原始尿培养报告' },
      });
  });
}

async function identifyDemo() {
  await userEvent.type(screen.getByLabelText('医生 ID'), 'DR-001');
  await userEvent.selectOptions(screen.getByLabelText('临床角色'), 'PHYSICIAN');
}

async function openItem() {
  await userEvent.click(
    await screen.findByRole('button', { name: '查看事项' }),
  );
  return screen.findByRole('region', { name: '事项详情' });
}

it('opens another patient’s ready item, focuses its encounter and trace, and accesses its result source', async () => {
  const requests = demo();
  render(<App />);
  expect(await screen.findByText(/脚本化决策/)).toBeVisible();
  expect(screen.getByLabelText('医生 ID')).toHaveValue('');
  expect(screen.getByLabelText('患者 ID')).toHaveValue('P-1001');
  expect(await screen.findByText('跟进尿培养')).toBeVisible();
  expect(screen.getByText('跟进血培养')).toBeVisible();

  const detail = await openItem();
  expect(screen.getByLabelText('患者 ID')).toHaveValue('P-1002');
  expect(screen.getByLabelText('就诊 ID')).toHaveValue('ENC-2002');
  expect(within(detail).getByText('等待本次尿培养')).toBeVisible();
  expect(within(detail).getByText('本次尿培养结果已返回')).toBeVisible();
  expect(await screen.findByText('DEMO-RUN')).toBeVisible();
  expect(screen.getByText('跟进血培养')).toBeVisible();
  expect(
    requests
      .find((r) => r.url.pathname.endsWith('/worklist'))
      ?.headers.get('X-Actor-Id'),
  ).toBe('DR-001');
  await userEvent.click(
    within(detail).getByRole('button', { name: '查看原始结果' }),
  );
  expect(await screen.findByText(/原始尿培养报告/)).toBeVisible();
});

it('shows results on first load and requires an explicit doctor before confirming them', async () => {
  const requests = demo();
  render(<App />);
  const detail = await openItem();
  const action = within(detail).getByRole('button', { name: '确认结果' });
  expect(action).toBeDisabled();
  expect(screen.getByLabelText('医生 ID')).toHaveValue('');
  expect(requests.some((request) => request.method === 'POST')).toBe(false);

  await userEvent.click(screen.getByRole('button', { name: '填入演示医生' }));
  expect(screen.getByLabelText('医生 ID')).toHaveValue('DR-001');
  await waitFor(() => expect(action).toBeEnabled());
  expect(requests.some((request) => request.method === 'POST')).toBe(false);
});

it('shows a truthful HTTP mode and waits for processing before confirming same-specimen follow-up', async () => {
  let release!: (response: Response) => void;
  const terminal = new Promise<Response>((resolve) => {
    release = resolve;
  });
  let processingReads = 0;
  const requests = demo(readyA, (r) => {
    const path = r.url.pathname;
    if (path.endsWith('/demo/status'))
      return json({ enabled: true, mode: 'http', model: 'demo-model' });
    if (r.method === 'POST' && path.endsWith('/events'))
      return json(
        { event_id: r.body?.event_id, accepted: true, duplicate: false },
        202,
      );
    if (path.endsWith('/processing')) {
      processingReads += 1;
      return processingReads === 1
        ? json({
            event_id: path.split('/').at(-2),
            status: 'PENDING',
            last_error: null,
            diagnostic: null,
          })
        : terminal;
    }
  });
  render(<App />);
  expect(await screen.findByText(/真实模型.*demo-model/)).toBeVisible();
  await identifyDemo();
  const detail = await openItem();
  const action = await within(detail).findByRole('button', {
    name: '确认并等待药敏',
  });
  await waitFor(() => expect(action).toBeEnabled());
  await userEvent.click(action);
  await waitFor(() => expect(processingReads).toBe(1));
  expect(within(detail).getByText('正在等待处理…')).toBeVisible();
  expect(
    within(detail).queryByText('已确认，继续等待药敏结果。'),
  ).not.toBeInTheDocument();
  const submitted = requests.find((r) => r.method === 'POST');
  expect(submitted?.headers.get('X-Actor-Role')).toBe('PHYSICIAN');
  expect(submitted?.body).toMatchObject({
    patient_id: 'P-1001',
    encounter_id: 'ENC-2001',
    event_type: 'PROGRESS_NOTE_CREATED',
    actor: { actor_id: 'DR-001', role: 'PHYSICIAN' },
    payload: {
      loop_id: 'LOOP-A',
      acknowledges_event_id: 'RESULT-A',
      next_item_key: 'SPEC-3001:SUSCEPTIBILITY',
      next_goal: '等待本次药敏结果',
    },
  });
  expect(String(submitted?.body?.event_id).length).toBeLessThanOrEqual(64);
  await act(async () =>
    release(
      json({
        event_id: submitted?.body?.event_id,
        status: 'DONE',
        last_error: null,
        diagnostic: null,
      }),
    ),
  );
  expect(
    await within(detail).findByText('已确认，继续等待药敏结果。'),
  ).toBeVisible();
});

it('keeps a failed confirmation visible and uses a new event only for an explicit retry', async () => {
  const writes: unknown[] = [];
  demo(readyB, (r) => {
    const path = r.url.pathname;
    if (r.method === 'POST' && path.endsWith('/events')) {
      writes.push(r.body?.event_id);
      expect(r.body?.payload).not.toHaveProperty('next_item_key');
      return json(
        { event_id: r.body?.event_id, accepted: true, duplicate: false },
        202,
      );
    }
    if (path.endsWith('/processing'))
      return json({
        event_id: path.split('/').at(-2),
        status: writes.length === 1 ? 'FAILED' : 'DONE',
        last_error: writes.length === 1 ? 'TOOL_QUERY_FAILED' : null,
        diagnostic: null,
      });
  });
  render(<App />);
  await identifyDemo();
  const detail = await openItem();
  const action = await within(detail).findByRole('button', {
    name: '确认结果',
  });
  await waitFor(() => expect(action).toBeEnabled());
  await userEvent.click(action);
  expect(await within(detail).findByText(/TOOL_QUERY_FAILED/)).toBeVisible();
  expect(writes).toHaveLength(1);
  await userEvent.click(
    within(detail).getByRole('button', { name: '重新提交确认' }),
  );
  expect(await within(detail).findByText('已确认本次结果。')).toBeVisible();
  expect(new Set(writes).size).toBe(2);
});

it('keeps both lists visible when their next poll fails', async () => {
  let reads = 0;
  demo(readyB, (r) => {
    if (r.url.pathname.endsWith('/worklist') && ++reads > 1)
      return json({ detail: '暂时无法查询' }, 503);
  });
  render(<App />);
  await identifyDemo();
  expect(await screen.findByText('跟进尿培养')).toBeVisible();
  expect(
    await screen.findByText(/列表更新失败/, {}, { timeout: 3000 }),
  ).toBeVisible();
  expect(screen.getByText('跟进尿培养')).toBeVisible();
  expect(screen.getByText('跟进血培养')).toBeVisible();
});

it('checks the same event when the original confirmation response was lost', async () => {
  const writes: Record<string, unknown>[] = [];
  demo(readyB, (r) => {
    const path = r.url.pathname;
    if (r.method === 'POST' && r.body && path.endsWith('/events')) {
      writes.push(r.body);
      return writes.length === 1
        ? json({ detail: '回执暂不可用' }, 503)
        : json({ detail: '事件已接收' }, 409);
    }
    if (path.endsWith('/processing'))
      return json({
        event_id: path.split('/').at(-2),
        status: 'DONE',
        last_error: null,
        diagnostic: null,
      });
  });
  render(<App />);
  await identifyDemo();
  const detail = await openItem();
  const action = await within(detail).findByRole('button', {
    name: '确认结果',
  });
  await waitFor(() => expect(action).toBeEnabled());
  await userEvent.click(action);
  expect(await within(detail).findByText(/回执暂不可用/)).toBeVisible();
  await userEvent.click(
    within(detail).getByRole('button', { name: '重试确认' }),
  );
  expect(await within(detail).findByText('已确认本次结果。')).toBeVisible();
  expect(writes).toHaveLength(2);
  expect(writes[1]).toEqual(writes[0]);
});

it('discards a late list response from the previous clinician', async () => {
  let release!: (response: Response) => void;
  const late = new Promise<Response>((resolve) => {
    release = resolve;
  });
  const requests = demo(readyB, (request) => {
    if (!request.url.pathname.endsWith('/worklist')) return;
    const actor = request.headers.get('X-Actor-Id');
    return actor === 'DR-001' ? late : json([]);
  });
  render(<App />);
  await identifyDemo();
  await waitFor(() =>
    expect(requests.some((r) => r.url.pathname.endsWith('/worklist'))).toBe(
      true,
    ),
  );
  await userEvent.clear(screen.getByLabelText('医生 ID'));
  await userEvent.type(screen.getByLabelText('医生 ID'), 'DR-002');
  expect(await screen.findByText('暂无待继续事项')).toBeVisible();
  await act(async () => release(json([readyA])));
  expect(
    screen.queryByText('本次血培养结果已返回', { exact: false }),
  ).not.toBeInTheDocument();
  expect(
    requests.find(
      (r) =>
        r.url.pathname.endsWith('/worklist') &&
        r.headers.get('X-Actor-Id') === 'DR-001',
    )?.signal?.aborted,
  ).toBe(true);
});
