import { afterEach, expect, it, vi } from 'vitest';
import { fireEvent,render, screen,waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ComponentPanel } from '@/features/equipment/ComponentPanel';
import { registryApi } from '@/shared/api/registry';
import type { InstalledComponent } from '@/shared/types/registry';
import {ApiError} from '@/shared/api/request';

vi.mock('@/shared/session/SessionContext', () => ({
  useSession: () => ({profile: {role: 'chief_engineer', siteId: 'site', timezone: 'UTC'}}),
}));

afterEach(() => vi.restoreAllMocks());

const part: InstalledComponent = {
  component_id: 'part-1', equipment_id: 'equipment-1', position_code: 'filter', name: 'Фильтр',
  part_number: null, serial_number: null, installed_on: '2026-01-01', removed_on: null, removal_reason: null,
  usage_unit: 'hour', initial_usage: '0.000', resource_limit: '4560.000', resource_basis: 'Паспорт',
  current_usage: '4680.000', remaining_usage: '0.000', resource_state: 'exhausted', revision: 1,
  measured_at: null, readings: [], normative_replacement: {status: 'exhausted', due_on: null, method: null, reason: null},
};

it('highlights the open resource section instead of always highlighting the reading button', async () => {
  vi.spyOn(registryApi, 'components').mockResolvedValue([part]);
  const user = userEvent.setup();
  render(<ComponentPanel equipmentId={part.equipment_id}/>);
  const resource = await screen.findByRole('button', {name: 'Параметры ресурса'});
  const reading = screen.getByRole('button', {name: 'Внести наработку'});
  const replacement = screen.getByRole('button', {name: 'Заменить деталь'});

  await user.click(resource);
  expect(screen.getByRole('button', {name: 'Сохранить ресурс'})).toBeVisible();
  expect(resource).toHaveAttribute('aria-expanded', 'true');
  expect(resource).toHaveClass('border-line-strong');
  expect(reading).toHaveAttribute('aria-expanded', 'false');
  expect(reading).not.toHaveClass('border-line-strong');
  await user.click(replacement);
  expect(resource).toHaveAttribute('aria-expanded', 'false');
  expect(replacement).toHaveAttribute('aria-expanded', 'true');
  expect(replacement).toHaveClass('border-line-strong');
  expect(screen.queryByRole('button', {name: 'Сохранить ресурс'})).not.toBeInTheDocument();
});

it('does not discard the edited resource when the user opens another action and comes back', async () => {
  vi.spyOn(registryApi, 'components').mockResolvedValue([part]);
  const user = userEvent.setup();
  render(<ComponentPanel equipmentId={part.equipment_id}/>);
  const resource = await screen.findByRole('button', {name: 'Параметры ресурса'});
  await user.click(resource);
  const input = screen.getByRole('spinbutton', {name: 'Уточнённый норматив ресурса'});
  await user.clear(input);
  await user.type(input, '4700');
  await user.click(screen.getByRole('button', {name: 'Внести наработку'}));
  expect(screen.queryByRole('spinbutton', {name: 'Уточнённый норматив ресурса'})).not.toBeInTheDocument();
  await user.click(resource);
  expect(screen.getByRole('spinbutton', {name: 'Уточнённый норматив ресурса'})).toHaveValue(4700);
});

it('saves an explicit calendar policy without converting months to meter readings',async()=>{
  vi.spyOn(registryApi,'components').mockResolvedValue([part]);
  vi.spyOn(registryApi,'updateComponent').mockResolvedValue(part);
  const user=userEvent.setup();render(<ComponentPanel equipmentId={part.equipment_id}/>);
  await user.click(await screen.findByRole('button',{name:'Параметры ресурса'}));
  await user.selectOptions(screen.getByLabelText('Учёт ресурса'),'calendar');
  expect(screen.getByLabelText('Срок календарного ресурса')).toHaveValue('');
  expect(screen.getByRole('button',{name:'Сохранить ресурс'})).toBeDisabled();
  await user.type(screen.getByLabelText('Срок календарного ресурса'),'6');
  await user.selectOptions(screen.getByLabelText('Единица календарного ресурса'),'month');
  await user.selectOptions(screen.getByLabelText('Правило конца месяца'),'clip');
  fireEvent.change(document.querySelector('[data-field-label="Опорная дата ресурса"]')!,{target:{value:'2026-01-15'}});
  await user.click(screen.getByRole('button',{name:'Сохранить ресурс'}));
  await waitFor(()=>expect(registryApi.updateComponent).toHaveBeenCalledTimes(1));
  expect(vi.mocked(registryApi.updateComponent).mock.calls[0]).toEqual([part.component_id,{
    expected_revision:1,name:part.name,part_number:null,serial_number:null,resource_limit:null,resource_basis:'Паспорт',
    calendar_resource:{format_version:1,unit:'month',count:6,anchor_on:'2026-01-15',month_end_rule:'clip'},
    idempotency_key:expect.any(String),
  }]);
});

it('keeps an unknown anchor and freezes the exact calendar command after an uncertain result',async()=>{
  vi.spyOn(registryApi,'components').mockResolvedValue([part]);
  vi.spyOn(registryApi,'updateComponent').mockRejectedValueOnce(new ApiError(408,'TESTONLY calendar outcome unknown'))
    .mockResolvedValue(part);
  const user=userEvent.setup();render(<ComponentPanel equipmentId={part.equipment_id}/>);
  await user.click(await screen.findByRole('button',{name:'Параметры ресурса'}));
  await user.selectOptions(screen.getByLabelText('Учёт ресурса'),'calendar');
  await user.type(screen.getByLabelText('Срок календарного ресурса'),'1');
  await user.selectOptions(screen.getByLabelText('Единица календарного ресурса'),'year');
  await user.selectOptions(screen.getByLabelText('Правило конца месяца'),'same_day');
  await user.click(screen.getByRole('button',{name:'Сохранить ресурс'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('TESTONLY calendar outcome unknown');
  expect(screen.getByLabelText('Учёт ресурса')).toBeDisabled();
  await user.click(screen.getByRole('button',{name:'Повторить сохранение ресурса'}));
  await waitFor(()=>expect(registryApi.updateComponent).toHaveBeenCalledTimes(2));
  const calls=vi.mocked(registryApi.updateComponent).mock.calls;
  expect(calls[1]).toEqual(calls[0]);
  expect(calls[0][1]).toHaveProperty('calendar_resource.anchor_on',null);
});
