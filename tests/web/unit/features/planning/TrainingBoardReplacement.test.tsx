import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { TrainingBoard } from '@/features/planning/TrainingBoard';
import type { Calendar } from '@/features/planning/SourceCalendar';

const mockRequest = vi.fn();

vi.mock('@/shared/api/request', () => ({
  request: (...args: unknown[]) => mockRequest(...args),
}));

vi.mock('@/shared/session/SessionContext', () => ({
  useSession: () => ({
    profile: {
      role: 'chief_engineer',
      trainingSite: true,
    },
  }),
}));

const calendarFixture: Calendar = {
  source: 'ГрафикТО_Репро29',
  month: '2027-01',
  timezone: 'Europe/Moscow',
  system: 'Система электроснабжения',
  training: true,
  capacity: 880,
  reserve: 440,
  count: 1,
  minutes: 60,
  overload: 0,
  replaced: false,
  stopped: false,
  days: [{ day: 1, date: '2027-01-01', weekday: 5 }],
  workers: [{ slot: 1, name: 'Иванов И.И.' }],
  worker_count: 1,
  tasks: [],
  excluded: [],
  clarifications: [],
} as unknown as Calendar;

const baseJob = {
  id: 'a'.repeat(20),
  day: 1,
  start: '2027-01-01T08:00',
  end: '2027-01-01T09:00',
  offset: 0,
  duration: 60,
  worker: 1,
  locked: false,
  order: 'НР-2027-01-001',
  title: 'Осмотр щита',
  kind: 'ТО1',
  minutes: 60,
  row: 4,
  window: [1, 1],
  period: '1/мес',
};

describe('TrainingBoard previous_orders replacement UX (#29)', () => {
  beforeEach(() => {
    mockRequest.mockReset();
  });

  it('shows warning for replaceable previous orders and sends replace_previous_orders=true on explicit confirm', async () => {
    mockRequest.mockImplementation((_url: string, init?: RequestInit) => {
      if (!init?.method || init.method === 'GET') {
        return Promise.resolve({
          revision: 3,
          replaced: false,
          stopped: false,
          state: 'released',
          action: 'release',
          jobs: [baseJob],
          loads: [60],
          workers: [1],
          worker_loads: [[60]],
          worker_labels: { '1': 'Иванов И.И.' },
          order_count: 1,
          roster_key: 'b'.repeat(64),
          history: [{ revision: 3, action: 'release' }],
          unplaced: [],
          previous_orders: {
            count: 8,
            replaceable: 8,
            blocking: 0,
            version: 1,
            analysis_id: 'prev-1',
            blocking_orders: [],
          },
        });
      }
      return Promise.resolve({ revision: 4, state: 'released', action: 'assign', order_count: 1, superseded_orders: 8 });
    });

    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <TrainingBoard source={calendarFixture} path="/api/v1/maintenance/document-analyses/a2/training-plan" />
      </MemoryRouter>,
    );

    expect(await screen.findByText(/По предыдущей версии книги \(v1\) уже выдано/i)).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Заменить и выдать задания' }));
    expect(screen.getByText(/Отозвать 8 прежних нарядов \(v1\)/i)).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Подтвердить замену' }));

    await waitFor(() => {
      const postCalls = mockRequest.mock.calls.filter(([, init]) => init?.method === 'POST');
      expect(postCalls).toHaveLength(1);
      const body = JSON.parse(String(postCalls[0][1].body));
      expect(body.action).toBe('assign');
      expect(body.replace_previous_orders).toBe(true);
    });
  });

  it('blocks assign button and stops approveAndIssue before assign when previous_orders.blocking > 0', async () => {
    const postActions: string[] = [];
    mockRequest.mockImplementation((_url: string, init?: RequestInit) => {
      if (!init?.method || init.method === 'GET') {
        return Promise.resolve({
          revision: 1,
          replaced: false,
          stopped: false,
          state: 'draft',
          action: 'calculate',
          jobs: [baseJob],
          loads: [60],
          workers: [1],
          worker_loads: [[60]],
          worker_labels: { '1': 'Иванов И.И.' },
          order_count: 0,
          roster_key: 'b'.repeat(64),
          history: [{ revision: 1, action: 'calculate' }],
          unplaced: [],
          previous_orders: {
            count: 8,
            replaceable: 7,
            blocking: 1,
            version: 1,
            analysis_id: 'prev-1',
            blocking_orders: [{ code: 'НР-2027-01-009', status: 'in_progress', reason: 'статус «в работе»' }],
          },
        });
      }
      const body = JSON.parse(String(init.body));
      postActions.push(body.action);
      return Promise.resolve({ revision: body.expected_revision + 1, roster_key: 'b'.repeat(64) });
    });

    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <TrainingBoard source={calendarFixture} path="/api/v1/maintenance/document-analyses/a2/training-plan" />
      </MemoryRouter>,
    );

    expect(await screen.findByText(/Выдача новых нарядов заблокирована/i)).toBeVisible();
    expect(screen.getByText(/НР-2027-01-009/)).toBeVisible();

    await user.click(screen.getByRole('button', { name: 'Утвердить и сформировать наряды' }));
    await user.click(screen.getByRole('button', { name: 'Подтвердить' }));

    await waitFor(() => {
      expect(postActions).toEqual(['approve', 'release']);
    });
  });
});
