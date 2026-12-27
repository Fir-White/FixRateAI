import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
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
  source: 'ГрафикТО_2',
  month: '2027-07',
  timezone: 'Europe/Moscow',
  system: 'Вентиляция',
  training: true,
  capacity: 100,
  reserve: 50,
  count: 1,
  minutes: 60,
  overload: 0,
  replaced: false,
  stopped: false,
  days: [
    { day: 1, date: '2027-07-01', weekday: 4 },
    { day: 2, date: '2027-07-02', weekday: 5 },
  ],
  workers: [{ slot: 1, name: 'Иванов И.И.' }],
  worker_count: 1,
  tasks: [],
  excluded: [],
  clarifications: [],
} as unknown as Calendar;

const basePlan = {
  revision: 1,
  replaced: false,
  stopped: false,
  state: 'draft',
  action: 'calculate',
  jobs: [
    {
      id: 'a'.repeat(20),
      day: 1,
      start: '2027-07-01T08:00',
      end: '2027-07-01T09:00',
      offset: 0,
      duration: 60,
      worker: 1,
      locked: false,
      title: 'Проверка приточной установки',
      kind: 'ТО1',
      minutes: 60,
      row: 4,
      window: [1, 1],
      period: '1/мес',
    },
  ],
  loads: [60, 0],
  workers: [1],
  worker_loads: [[60], [0]],
  worker_labels: { '1': 'Иванов И.И.' },
  order_count: 0,
  roster_key: 'b'.repeat(64),
  history: [{ revision: 1, action: 'calculate' }],
  unplaced: [],
};

describe('TrainingBoard multi-schedule site_load and export-all (#55)', () => {
  beforeEach(() => {
    mockRequest.mockReset();
  });

  it('hides total load row when there is only one active schedule', async () => {
    mockRequest.mockResolvedValue({
      ...basePlan,
      site_load: {
        active_schedule_count: 1,
        show_total_row: false,
        days: [
          {
            date: '2027-07-01',
            current_minutes: 60,
            other_schedules_minutes: 0,
            assigned_orders_minutes: 0,
            draft_minutes: 0,
            total_minutes: 60,
            capacity_minutes: 100,
            total_pct: 60,
            overloaded: false,
            sources: [],
          },
          {
            date: '2027-07-02',
            current_minutes: 0,
            other_schedules_minutes: 0,
            assigned_orders_minutes: 0,
            draft_minutes: 0,
            total_minutes: 0,
            capacity_minutes: 100,
            total_pct: 0,
            overloaded: false,
            sources: [],
          },
        ],
      },
    });

    render(
      <MemoryRouter>
        <TrainingBoard source={calendarFixture} path="/api/v1/maintenance/document-analyses/a2/training-plan" />
      </MemoryRouter>,
    );

    expect(await screen.findByText('Загрузка смен (% от фонда)')).toBeVisible();
    expect(screen.queryByTestId('site-total-load-row')).not.toBeInTheDocument();
  });

  it('shows total load row, overload warning, breakdown, and all-orders export link for multiple schedules', async () => {
    mockRequest.mockResolvedValue({
      ...basePlan,
      site_load: {
        active_schedule_count: 2,
        show_total_row: true,
        days: [
          {
            date: '2027-07-01',
            current_minutes: 60,
            other_schedules_minutes: 20,
            assigned_orders_minutes: 40,
            draft_minutes: 15,
            total_minutes: 120,
            capacity_minutes: 100,
            total_pct: 120,
            overloaded: true,
            sources: [{ kind: 'assigned', label: 'Наряды: ГрафикТО_1', minutes: 40 }],
          },
          {
            date: '2027-07-02',
            current_minutes: 0,
            other_schedules_minutes: 0,
            assigned_orders_minutes: 30,
            draft_minutes: 0,
            total_minutes: 30,
            capacity_minutes: 100,
            total_pct: 30,
            overloaded: false,
            sources: [{ kind: 'assigned', label: 'Наряды: ГрафикТО_1', minutes: 30 }],
          },
        ],
      },
    });

    render(
      <MemoryRouter>
        <TrainingBoard source={calendarFixture} path="/api/v1/maintenance/document-analyses/a2/training-plan" />
      </MemoryRouter>,
    );

    const totalRow = await screen.findByTestId('site-total-load-row');
    expect(totalRow).toBeVisible();
    expect(totalRow).toHaveTextContent('Общая загрузка по всем графикам');
    expect(totalRow).toHaveTextContent('120%');
    expect(totalRow).toHaveTextContent('30%');
    expect(screen.getByText(/Превышен дневной фонд ТО по всем графикам \(120%\)/)).toBeVisible();
    expect(screen.getByText(/Наряды: ГрафикТО_1/)).toBeVisible();

    const exportAllLink = screen.getByRole('link', { name: 'Скачать все наряды' });
    expect(exportAllLink).toHaveAttribute('href', '/api/v1/maintenance/work-orders/export-all.xlsx?month=2027-07');
  });
});
