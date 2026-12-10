import { afterEach, expect, it, vi } from 'vitest';
import { act,fireEvent,render, screen,waitFor,within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ComponentPanel } from '@/features/equipment/ComponentPanel';
import { registryApi } from '@/shared/api/registry';
import type { InstalledComponent } from '@/shared/types/registry';
import {ApiError} from '@/shared/api/request';

vi.mock('@/shared/session/SessionContext', () => ({
  useSession: () => ({profile: {role: 'chief_engineer', siteId: 'site', timezone: 'UTC'}}),
}));

afterEach(() => {vi.restoreAllMocks();sessionStorage.clear();});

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

it('preserves exact uncertain resource A through sibling B save, loading and the committed A revision',async()=>{
  const sibling={...part,component_id:'part-2',position_code:'motor',name:'Двигатель'};
  let resolve!: (rows:InstalledComponent[])=>void;
  const refreshed=new Promise<InstalledComponent[]>(done=>{resolve=done;});
  vi.spyOn(registryApi,'components').mockResolvedValueOnce([part,sibling]).mockReturnValueOnce(refreshed);
  vi.spyOn(registryApi,'updateComponent').mockRejectedValueOnce(new ApiError(408,'TESTONLY lost A')).mockResolvedValue({...part,revision:2});
  vi.spyOn(registryApi,'reading').mockResolvedValue(sibling);
  const user=userEvent.setup();render(<ComponentPanel equipmentId={part.equipment_id}/>);
  await user.click((await screen.findAllByRole('button',{name:'Параметры ресурса'}))[0]);
  fireEvent.change(screen.getByLabelText('Уточнённый норматив ресурса'),{target:{value:'4700'}});
  await user.click(screen.getByRole('button',{name:'Сохранить ресурс'}));
  await screen.findByRole('button',{name:'Повторить сохранение ресурса'});
  const original=structuredClone(vi.mocked(registryApi.updateComponent).mock.calls[0]);
  await user.click(screen.getAllByRole('button',{name:'Внести наработку'})[1]);
  fireEvent.change(screen.getByLabelText('Примечание к показанию'),{target:{value:'TESTONLY reading B'}});
  await user.click(screen.getByRole('button',{name:'Сохранить показание'}));
  await waitFor(()=>expect(registryApi.components).toHaveBeenCalledTimes(2));
  expect(screen.getByRole('button',{name:'Повторить сохранение ресурса'})).toBeInTheDocument();
  await act(async()=>resolve([{...part,revision:2,resource_limit:'4700.000'},sibling]));
  await user.click(await screen.findByRole('button',{name:'Повторить сохранение ресурса'}));
  await waitFor(()=>expect(registryApi.updateComponent).toHaveBeenCalledTimes(2));
  expect(vi.mocked(registryApi.updateComponent).mock.calls[1]).toEqual(original);
  expect(original[1].expected_revision).toBe(1);
});
it('does not silently rebase raw resource A onto a concurrently changed revision after B refresh',async()=>{
  const sibling={...part,component_id:'part-2',position_code:'motor',name:'Двигатель'};
  vi.spyOn(registryApi,'components').mockResolvedValueOnce([part,sibling])
    .mockResolvedValue([{...part,revision:2,resource_limit:'4800.000'},sibling]);
  vi.spyOn(registryApi,'updateComponent').mockRejectedValue(new ApiError(409,'REVISION_CONFLICT'));
  vi.spyOn(registryApi,'reading').mockResolvedValue(sibling);
  const user=userEvent.setup();render(<ComponentPanel equipmentId={part.equipment_id}/>);
  await user.click((await screen.findAllByRole('button',{name:'Параметры ресурса'}))[0]);
  fireEvent.change(screen.getByLabelText('Уточнённый норматив ресурса'),{target:{value:'4700'}});
  await user.click(screen.getAllByRole('button',{name:'Внести наработку'})[1]);
  fireEvent.change(screen.getByLabelText('Примечание к показанию'),{target:{value:'TESTONLY B'}});
  await user.click(screen.getByRole('button',{name:'Сохранить показание'}));
  await waitFor(()=>expect(registryApi.components).toHaveBeenCalledTimes(2));
  await user.click(screen.getByRole('button',{name:'Сохранить ресурс'}));
  await waitFor(()=>expect(registryApi.updateComponent).toHaveBeenCalledTimes(1));
  expect(vi.mocked(registryApi.updateComponent).mock.calls[0][1].expected_revision).toBe(1);
  expect(screen.getByLabelText('Уточнённый норматив ресурса')).toHaveValue(4700);
});
it.each(['reading','replacement'] as const)('also pins the base revision of an opened %s form through sibling refresh',async(kind)=>{
  const sibling={...part,component_id:'part-2',position_code:'motor',name:'Двигатель'};
  vi.spyOn(registryApi,'components').mockResolvedValueOnce([part,sibling]).mockResolvedValue([{...part,revision:2},sibling]);
  vi.spyOn(registryApi,'reading').mockImplementation(async identity=>{
    if(identity===part.component_id)throw new ApiError(409,'REVISION_CONFLICT');
    return sibling;
  });
  vi.spyOn(registryApi,'replace').mockRejectedValue(new ApiError(409,'REVISION_CONFLICT'));
  const user=userEvent.setup();render(<ComponentPanel equipmentId={part.equipment_id}/>);
  const a=within((await screen.findByRole('heading',{name:'Фильтр'})).closest('.ui-card') as HTMLElement);
  const b=within(screen.getByRole('heading',{name:'Двигатель'}).closest('.ui-card') as HTMLElement);
  await user.click(a.getByRole('button',{name:kind==='reading'?'Внести наработку':'Заменить деталь'}));
  if(kind==='reading')fireEvent.change(a.getByLabelText('Примечание к показанию'),{target:{value:'TESTONLY A'}});
  else {
    fireEvent.change(a.getByLabelText('Причина замены'),{target:{value:'TESTONLY replace A'}});
    fireEvent.change(a.getByLabelText('Наработка при установке'),{target:{value:'0'}});
  }
  await user.click(b.getByRole('button',{name:'Внести наработку'}));
  fireEvent.change(b.getByLabelText('Примечание к показанию'),{target:{value:'TESTONLY B'}});
  await user.click(b.getByRole('button',{name:'Сохранить показание'}));
  await waitFor(()=>expect(registryApi.components).toHaveBeenCalledTimes(2));
  await user.click(a.getByRole('button',{name:kind==='reading'?'Сохранить показание':'Сохранить деталь'}));
  await a.findByRole('alert');
  if(kind==='reading')expect(vi.mocked(registryApi.reading).mock.calls.find(call=>call[0]===part.component_id)?.[1].expected_revision).toBe(1);
  else expect(vi.mocked(registryApi.replace).mock.calls[0][1].expected_revision).toBe(1);
});
it('installs calendar life with initial usage in one keyed command without inferring its anchor',async()=>{
  vi.spyOn(registryApi,'components').mockResolvedValue([]);
  vi.spyOn(registryApi,'install').mockResolvedValue(part);
  const user=userEvent.setup();render(<ComponentPanel equipmentId={part.equipment_id}/>);
  await user.click(screen.getByRole('button',{name:'Установить деталь'}));
  fireEvent.change(screen.getByLabelText('Позиция в оборудовании'),{target:{value:'new-filter'}});
  fireEvent.change(screen.getByLabelText('Название детали'),{target:{value:'Новый фильтр'}});
  fireEvent.change(screen.getByLabelText('Наработка при установке'),{target:{value:'1600'}});
  await user.selectOptions(screen.getByLabelText('Учёт ресурса новой детали'),'calendar');
  expect(document.querySelector('[data-field-label="Опорная дата новой детали"]')).toHaveValue('');
  fireEvent.change(screen.getByLabelText('Срок ресурса новой детали'),{target:{value:'6'}});
  await user.selectOptions(screen.getByLabelText('Единица срока новой детали'),'month');
  await user.selectOptions(screen.getByLabelText('Конец месяца для новой детали'),'clip');
  fireEvent.change(screen.getByLabelText('Источник норматива ресурса'),{target:{value:'Паспорт'}});
  await user.click(screen.getByRole('button',{name:'Сохранить деталь'}));
  await waitFor(()=>expect(registryApi.install).toHaveBeenCalledTimes(1));
  expect(vi.mocked(registryApi.install).mock.calls[0][1]).toMatchObject({initial_usage:'1600.000',resource_limit:null,idempotency_key:expect.any(String),
    calendar_resource:{format_version:1,count:6,unit:'month',anchor_on:null,month_end_rule:'clip'}});
});
it('restores a complete uncertain replacement even after reload shows the old component removed',async()=>{
  const removed={...part,revision:2,removed_on:'2026-12-10'},installed={...part,component_id:'new-part',name:'Новая деталь'};
  vi.spyOn(registryApi,'components').mockResolvedValueOnce([part]).mockResolvedValue([removed,installed]);
  vi.spyOn(registryApi,'replace').mockRejectedValueOnce(new ApiError(408,'TESTONLY replacement unknown'))
    .mockResolvedValue({removed,installed});
  const user=userEvent.setup(),rendered=render(<ComponentPanel equipmentId={part.equipment_id}/>);
  await user.click(await screen.findByRole('button',{name:'Заменить деталь'}));
  fireEvent.change(screen.getByLabelText('Причина замены'),{target:{value:'Подтверждённая замена'}});
  fireEvent.change(screen.getByLabelText('Наработка при установке'),{target:{value:'0'}});
  await user.click(screen.getByRole('button',{name:'Сохранить деталь'}));
  await screen.findByRole('button',{name:'Повторить ту же замену'});
  const original=structuredClone(vi.mocked(registryApi.replace).mock.calls[0]);
  rendered.unmount();render(<ComponentPanel equipmentId={part.equipment_id}/>);
  await user.click(await screen.findByRole('button',{name:'Повторить ту же замену'}));
  await waitFor(()=>expect(registryApi.replace).toHaveBeenCalledTimes(2));
  expect(vi.mocked(registryApi.replace).mock.calls[1]).toEqual(original);
  expect(original[1]).toMatchObject({expected_revision:1,idempotency_key:expect.any(String)});
});
it('restores the exact uncertain resource command after reload has already observed its committed revision',async()=>{
  vi.spyOn(registryApi,'components').mockResolvedValueOnce([part]).mockResolvedValue([{...part,revision:2,
    resource_limit:null,calendar_resource:{format_version:1,unit:'year',count:1,anchor_on:null,month_end_rule:'same_day'}}]);
  vi.spyOn(registryApi,'updateComponent').mockRejectedValueOnce(new ApiError(408,'TESTONLY resource unknown'))
    .mockResolvedValue({...part,revision:2,resource_limit:null,
      calendar_resource:{format_version:1,unit:'year',count:1,anchor_on:null,month_end_rule:'same_day'}});
  const user=userEvent.setup(),rendered=render(<ComponentPanel equipmentId={part.equipment_id}/>);
  await user.click(await screen.findByRole('button',{name:'Параметры ресурса'}));
  await user.selectOptions(screen.getByLabelText('Учёт ресурса'),'calendar');
  fireEvent.change(screen.getByLabelText('Срок календарного ресурса'),{target:{value:'1'}});
  await user.selectOptions(screen.getByLabelText('Единица календарного ресурса'),'year');
  await user.selectOptions(screen.getByLabelText('Правило конца месяца'),'same_day');
  await user.click(screen.getByRole('button',{name:'Сохранить ресурс'}));
  await screen.findByRole('button',{name:'Повторить сохранение ресурса'});
  const original=structuredClone(vi.mocked(registryApi.updateComponent).mock.calls[0]);
  rendered.unmount();render(<ComponentPanel equipmentId={part.equipment_id}/>);
  await user.click(await screen.findByRole('button',{name:'Повторить сохранение ресурса'}));
  await waitFor(()=>expect(registryApi.updateComponent).toHaveBeenCalledTimes(2));
  expect(vi.mocked(registryApi.updateComponent).mock.calls[1]).toEqual(original);
  expect(original[1]).toMatchObject({expected_revision:1,idempotency_key:expect.any(String)});
});
it('does not start another mutation of the same instance while its resource outcome is uncertain',async()=>{
  const sibling={...part,component_id:'part-2',name:'Двигатель',position_code:'motor'};
  vi.spyOn(registryApi,'components').mockResolvedValue([part,sibling]);
  vi.spyOn(registryApi,'updateComponent').mockRejectedValue(new ApiError(408,'TESTONLY unknown'));
  const user=userEvent.setup();render(<ComponentPanel equipmentId={part.equipment_id}/>);
  const a=within((await screen.findByRole('heading',{name:'Фильтр'})).closest('.ui-card') as HTMLElement);
  const b=within(screen.getByRole('heading',{name:'Двигатель'}).closest('.ui-card') as HTMLElement);
  await user.click(a.getByRole('button',{name:'Параметры ресурса'}));
  await user.click(a.getByRole('button',{name:'Сохранить ресурс'}));
  await a.findByRole('button',{name:'Повторить сохранение ресурса'});
  expect(a.getByRole('button',{name:'Заменить деталь'})).toBeDisabled();
  expect(a.getByRole('button',{name:'Внести наработку'})).toBeDisabled();
  expect(b.getByRole('button',{name:'Внести наработку'})).toBeEnabled();
});
it('restores a resource pending before another saved form and interlocks that form itself',async()=>{
  vi.spyOn(registryApi,'components').mockResolvedValue([part]);
  vi.spyOn(registryApi,'updateComponent').mockRejectedValue(new ApiError(408,'TESTONLY resource unknown'));
  vi.spyOn(registryApi,'replace').mockResolvedValue({removed:{...part,removed_on:'2026-12-10'},installed:null});
  const user=userEvent.setup(),rendered=render(<ComponentPanel equipmentId={part.equipment_id}/>);
  await user.click(await screen.findByRole('button',{name:'Заменить деталь'}));
  fireEvent.change(screen.getByLabelText('Причина замены'),{target:{value:'Сохранённый черновик замены'}});
  fireEvent.change(screen.getByLabelText('Наработка при установке'),{target:{value:'0'}});
  await user.click(screen.getByRole('button',{name:'Закрыть, сохранив ввод'}));
  await user.click(screen.getByRole('button',{name:'Параметры ресурса'}));
  await user.click(screen.getByRole('button',{name:'Сохранить ресурс'}));
  await screen.findByRole('button',{name:'Повторить сохранение ресурса'});
  rendered.unmount();render(<ComponentPanel equipmentId={part.equipment_id}/>);
  const otherSave=await screen.findByRole('button',{name:'Сохранить деталь',hidden:true});
  expect(otherSave).toBeDisabled();
  fireEvent.submit(otherSave.closest('form')!);
  expect(registryApi.replace).not.toHaveBeenCalled();
  expect(screen.getByRole('button',{name:'Повторить сохранение ресурса'})).toBeVisible();
});
