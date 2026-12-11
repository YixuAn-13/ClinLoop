import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, ApiError } from '../api/client';
import type { ScenarioState } from '../api/types';
import DemoDirectorBar from './DemoDirectorBar';

const viewer = { actor_id: 'DR-001', role: 'PHYSICIAN' as const };

function makeState(doneCount: number, pendingStep?: number): ScenarioState {
  const titles = [
    '两位患者查房计划与医嘱入库',
    '患者 B 尿培养结果先到',
    '患者 A 其他标本结果到达（隔离不唤醒）',
    '患者 A 血培养阳性结果到达（含重复 409 验证）',
    '医生确认 A 结果并建立同标本药敏等待',
    '患者 A 药敏结果到达（二次恢复取证）',
    '生成患者 A 交接草稿（待人工核对封存）',
  ];
  return {
    total_steps: 7,
    current_step: doneCount,
    steps: titles.map((title, idx) => ({
      index: idx + 1,
      title,
      status:
        idx + 1 <= doneCount
          ? 'DONE'
          : idx + 1 === pendingStep
            ? 'PENDING'
            : 'PENDING',
    })),
  };
}

describe('DemoDirectorBar', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('hides cleanly when scenario control endpoint returns 404', async () => {
    vi.spyOn(api, 'getDemoScenarioState').mockRejectedValue(
      new ApiError(404, 'Not Found'),
    );
    const { container } = render(
      <DemoDirectorBar viewer={viewer} onUpdated={vi.fn()} />,
    );
    await waitFor(() => expect(container.firstChild).toBeNull());
  });

  it('steps asynchronously, polls until Worker marks DONE, and shows 409 badge', async () => {
    const user = userEvent.setup();
    const onUpdated = vi.fn();
    vi.spyOn(api, 'getDemoScenarioState')
      .mockResolvedValueOnce(makeState(3))
      .mockResolvedValueOnce(makeState(3, 4))
      .mockResolvedValueOnce(makeState(4));
    vi.spyOn(api, 'stepDemoScenario').mockResolvedValue({
      step: 4,
      event_ids: ['EVT-1002'],
      summary: '患者 A 血培养阳性结果到达（含重复 409 验证）',
      state: makeState(3, 4),
      duplicate_check_status: 409,
      handoff_id: null,
    });
    vi.spyOn(api, 'getEventProcessing').mockResolvedValue({
      event_id: 'EVT-1002',
      status: 'PENDING',
      last_error: null,
      diagnostic: null,
    });

    render(
      <DemoDirectorBar
        viewer={viewer}
        onUpdated={onUpdated}
        pollIntervalMs={10}
        pollTimeoutMs={1000}
      />,
    );

    const nextButton = await screen.findByRole('button', {
      name: /推进下一步（第 4 步）/,
    });
    await user.click(nextButton);

    expect(await screen.findByText(/进度 4 \/ 7/)).toBeInTheDocument();
    expect(screen.getByText(/重复事件拦截 HTTP 409/)).toBeInTheDocument();
    expect(onUpdated).toHaveBeenCalledTimes(1);
  });

  it('surfaces worker failure error code instead of silently skipping', async () => {
    const user = userEvent.setup();
    vi.spyOn(api, 'getDemoScenarioState')
      .mockResolvedValueOnce(makeState(0))
      .mockResolvedValueOnce(makeState(0, 1));
    vi.spyOn(api, 'stepDemoScenario').mockResolvedValue({
      step: 1,
      event_ids: ['EVT-1001'],
      summary: '两位患者查房计划与医嘱入库',
      state: makeState(0, 1),
      duplicate_check_status: null,
      handoff_id: null,
    });
    vi.spyOn(api, 'getEventProcessing').mockResolvedValue({
      event_id: 'EVT-1001',
      status: 'FAILED',
      last_error: 'MODEL_TIMEOUT',
      diagnostic: null,
    });

    render(
      <DemoDirectorBar
        viewer={viewer}
        onUpdated={vi.fn()}
        pollIntervalMs={10}
        pollTimeoutMs={1000}
      />,
    );

    await user.click(
      await screen.findByRole('button', { name: /推进下一步（第 1 步）/ }),
    );
    expect(await screen.findByRole('alert')).toHaveTextContent('MODEL_TIMEOUT');
  });
});
