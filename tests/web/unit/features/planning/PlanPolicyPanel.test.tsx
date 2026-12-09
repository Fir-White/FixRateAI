import { useState } from 'react';
import { beforeEach,expect,it,vi } from 'vitest';
import { act,fireEvent,render,screen,waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import PlanPolicyPanel from '@/features/planning/PlanPolicyPanel';
import { PolicyFields,newPolicy,reviewedPolicy } from '@/features/planning/PolicyFields';
import {shiftPolicy} from './shiftBudgetFixture';
import { draftPlansApi as api,type DraftRecord } from '@/shared/api/draftPlans';
import {ApiError} from '@/shared/api/request';
import {policyForm,serializePolicyForm} from '@/features/planning/policyForm';
import {ApiQueryProvider} from '@/shared/lib/ApiQueryProvider';
import {invalidateApiQueries} from '@/shared/lib/apiQueryCache';

const record={draft_id:'draft',revision:3} as DraftRecord;
beforeEach(()=>{vi.restoreAllMocks();vi.spyOn(api,'policy').mockResolvedValue({record,policy:newPolicy()});vi.spyOn(api,'changePolicy').mockResolvedValue({...record,revision:4});});
function Fields(){const [value,setValue]=useState(()=>policyForm(newPolicy()));return <><PolicyFields value={value} onChange={setValue} timezone="Asia/Yekaterinburg"/><output data-testid="policy">{JSON.stringify(serializePolicyForm(value).policy)}</output></>;}
it('requires explicit sources and reconfirmation after changing capacity or access',async()=>{
  const user=userEvent.setup();render(<Fields/>);
  expect(screen.getByLabelText('Статус полезной ёмкости').querySelector('option[value="confirmed"]')).toBeDisabled();
  await user.selectOptions(screen.getByLabelText('Способ учёта ёмкости'),'daily');
  fireEvent.change(screen.getByLabelText('Полезная ёмкость сотрудника за 24 часа присутствия'),{target:{value:'8'}});
  await user.type(screen.getByLabelText('Источник политики ёмкости'),'TEST ONLY approved capacity');
  await user.selectOptions(screen.getByLabelText('Статус полезной ёмкости'),'confirmed');
  expect(screen.getByTestId('policy')).toHaveTextContent('"capacity_confirmed":true');
  fireEvent.change(screen.getByLabelText('Полезная ёмкость сотрудника за 24 часа присутствия'),{target:{value:'10'}});
  expect(screen.getByLabelText('Статус полезной ёмкости')).toHaveValue('provisional');
  await user.selectOptions(screen.getByLabelText('Режим доступа к объекту'),'weekly');
  await user.click(screen.getByLabelText('Окончание на следующий день, окно 1'));
  expect(screen.getByTestId('policy')).toHaveTextContent('"end_minute":2460');
  await user.type(screen.getByLabelText('Основание режима доступа'),'TEST ONLY overnight window');
  await user.selectOptions(screen.getByLabelText('Статус доступа к объекту'),'confirmed');
  await user.selectOptions(screen.getByLabelText('День недели, окно 1'),'7');
  expect(screen.getByLabelText('Статус доступа к объекту')).toHaveValue('provisional');
});
it('retains edits after a conflict, reuses the retry key and returns the new version after success',async()=>{
  vi.mocked(api.changePolicy).mockRejectedValueOnce(new ApiError(409,'Версия плана изменилась'));
  const onSaved=vi.fn(),user=userEvent.setup();render(<PlanPolicyPanel record={record} mayEdit timezone="UTC" onSaved={onSaved}/>);
  await user.click(await screen.findByRole('button',{name:'Изменить условия расчёта'}));
  await user.type(screen.getByLabelText('Причина изменения условий'),'TEST ONLY reviewed access');
  await user.selectOptions(screen.getByLabelText('Режим доступа к объекту'),'unrestricted');
  await user.click(screen.getByRole('button',{name:'Сохранить условия новой версией'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('Версия плана изменилась');
  expect(screen.getByLabelText('Причина изменения условий')).toHaveValue('TEST ONLY reviewed access');
  expect(screen.getByLabelText('Режим доступа к объекту')).toHaveValue('unrestricted');
  await user.click(screen.getByRole('button',{name:'Сохранить условия новой версией'}));
  await waitFor(()=>expect(onSaved).toHaveBeenCalledWith({...record,revision:4}));
  const calls=vi.mocked(api.changePolicy).mock.calls;
  expect(calls[0][1]).toEqual(calls[1][1]);expect(calls[0][1].expected_revision).toBe(3);
});
it('keeps unsaved values when collapsed and exposes historical versions without mutations',async()=>{
  const user=userEvent.setup(),{rerender}=render(<PlanPolicyPanel record={record} mayEdit timezone="UTC" onSaved={vi.fn()}/>);
  await user.click(await screen.findByRole('button',{name:'Изменить условия расчёта'}));
  await user.type(screen.getByLabelText('Причина изменения условий'),'My draft');
  await user.click(screen.getByRole('button',{name:'Свернуть параметры'}));
  expect(screen.queryByRole('textbox',{name:'Причина изменения условий'})).not.toBeInTheDocument();
  await user.click(screen.getByRole('button',{name:'Изменить условия расчёта'}));
  expect(screen.getByLabelText('Причина изменения условий')).toHaveValue('My draft');
  rerender(<PlanPolicyPanel record={record} mayEdit={false} timezone="UTC" onSaved={vi.fn()}/>);
  expect(screen.queryByRole('button',{name:'Изменить условия расчёта'})).not.toBeInTheDocument();
  expect(screen.queryByRole('button',{name:'Сохранить условия новой версией'})).not.toBeInTheDocument();expect(api.changePolicy).not.toHaveBeenCalled();
});

it('opens the matching shift editor without exposing the incompatible daily field',async()=>{
  vi.mocked(api.policy).mockResolvedValue({record,policy:shiftPolicy});
  render(<PlanPolicyPanel record={record} mayEdit timezone="UTC" onSaved={vi.fn()}/>);
  const summary=await screen.findByLabelText('Условия расчёта версии');
  expect(summary).toHaveTextContent('Фонд по сменам');
  expect(summary.textContent?.replace(/\s/g,' ')).toContain('учётный — 1 320 мин');
  expect(summary).toHaveTextContent('плановый — 880 мин');
  expect(summary).toHaveTextContent('резерв — 440 мин');
  expect(summary).toHaveTextContent('TEST ONLY explicit shift fund');
  expect(summary).toHaveTextContent('Учитываются все известные интервалы занятости');
  await userEvent.setup().click(screen.getByRole('button',{name:'Изменить условия расчёта'}));
  expect(screen.queryByRole('spinbutton',{name:'Полезная ёмкость сотрудника за 24 часа присутствия'})).not.toBeInTheDocument();
  expect(screen.getByLabelText('Учётный фонд на смену, мин')).toHaveValue('1320');
  expect(screen.getByLabelText('Плановый фонд на смену, мин')).toHaveValue('880');
  expect(api.changePolicy).not.toHaveBeenCalled();
});

it('preserves the nested shift fund when reviewing a policy and keeps legacy missing/null distinct',()=>{
  expect(reviewedPolicy(shiftPolicy).shift_budget).toEqual(shiftPolicy.shift_budget);
  expect(reviewedPolicy(newPolicy())).not.toHaveProperty('shift_budget');
  expect(reviewedPolicy({...newPolicy(),shift_budget:null}).shift_budget).toBeNull();
});

it('reads an unconfirmed shift policy without offering mutations to a reader',async()=>{
  vi.mocked(api.policy).mockResolvedValue({record,policy:{...shiftPolicy,capacity_confirmed:false,capacity_status:'provisional'}});
  render(<PlanPolicyPanel record={record} mayEdit={false} timezone="UTC" onSaved={vi.fn()}/>);
  expect(await screen.findByLabelText('Условия расчёта версии')).toHaveTextContent('Фонд по сменам · Предварительно');
  expect(screen.getByText(/Неизвестные значения блокируют утверждение/)).toBeVisible();
  expect(screen.queryByRole('button',{name:'Изменить условия расчёта'})).not.toBeInTheDocument();
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  expect(api.changePolicy).not.toHaveBeenCalled();
});

it('resets an open editor at the revision boundary and reads the selected shift policy',async()=>{
  const user=userEvent.setup(),{rerender}=render(<PlanPolicyPanel record={record} mayEdit timezone="UTC" onSaved={vi.fn()}/>);
  await user.click(await screen.findByRole('button',{name:'Изменить условия расчёта'}));
  await user.type(screen.getByLabelText('Причина изменения условий'),'TEST ONLY unsaved daily policy');
  const next={...record,revision:4};
  vi.mocked(api.policy).mockResolvedValue({record:next,policy:shiftPolicy});
  rerender(<PlanPolicyPanel record={next} mayEdit timezone="UTC" onSaved={vi.fn()}/>);
  expect(await screen.findByLabelText('Учётный фонд на смену, мин')).toHaveValue('1320');
  expect(screen.getByLabelText('Причина изменения условий')).toHaveValue('');
  expect(screen.queryByRole('spinbutton',{name:'Полезная ёмкость сотрудника за 24 часа присутствия'})).not.toBeInTheDocument();
  expect(api.changePolicy).not.toHaveBeenCalled();
});

it('saves explicit shift minutes in a new revision after reconfirming the changed fund',async()=>{
  vi.mocked(api.policy).mockResolvedValue({record,policy:shiftPolicy});
  const user=userEvent.setup();render(<PlanPolicyPanel record={record} mayEdit timezone="UTC" onSaved={vi.fn()}/>);
  await user.click(await screen.findByRole('button',{name:'Изменить условия расчёта'}));
  await user.clear(screen.getByLabelText('Учётный фонд на смену, мин'));
  await user.type(screen.getByLabelText('Учётный фонд на смену, мин'),'600');
  await user.clear(screen.getByLabelText('Плановый фонд на смену, мин'));
  await user.type(screen.getByLabelText('Плановый фонд на смену, мин'),'450');
  expect(screen.getByLabelText('Резерв на смену')).toHaveTextContent('150 мин');
  expect(screen.getByLabelText('Статус полезной ёмкости')).toHaveValue('provisional');
  await user.selectOptions(screen.getByLabelText('Статус полезной ёмкости'),'confirmed');
  await user.type(screen.getByLabelText('Причина изменения условий'),'TEST ONLY explicit new fund');
  await user.click(screen.getByRole('button',{name:'Сохранить условия новой версией'}));
  await waitFor(()=>expect(api.changePolicy).toHaveBeenCalledTimes(1));
  expect(api.changePolicy).toHaveBeenCalledWith('draft',expect.objectContaining({expected_revision:3,
    policy:expect.objectContaining({capacity_hours_per_24h:null,capacity_confirmed:true,access_status:'confirmed',
      shift_budget:{format_version:1,accounted_minutes:600,planned_minutes:450,booking_charge_rule:'all_known_intervals'}})}));
});

it('keeps invalid raw shift input across modes and collapse without submitting a stale policy',async()=>{
  vi.mocked(api.policy).mockResolvedValue({record,policy:shiftPolicy});
  const user=userEvent.setup();render(<PlanPolicyPanel record={record} mayEdit timezone="UTC" onSaved={vi.fn()}/>);
  await user.click(await screen.findByRole('button',{name:'Изменить условия расчёта'}));
  await user.clear(screen.getByLabelText('Плановый фонд на смену, мин'));
  await user.type(screen.getByLabelText('Плановый фонд на смену, мин'),'450.5');
  await user.type(screen.getByLabelText('Причина изменения условий'),'TEST ONLY retained reason');
  expect(screen.getByRole('button',{name:'Сохранить условия новой версией'})).toBeDisabled();
  await user.selectOptions(screen.getByLabelText('Способ учёта ёмкости'),'daily');
  await user.type(screen.getByLabelText('Полезная ёмкость сотрудника за 24 часа присутствия'),'8.5');
  await user.selectOptions(screen.getByLabelText('Способ учёта ёмкости'),'shift');
  expect(screen.getByLabelText('Плановый фонд на смену, мин')).toHaveValue('450.5');
  await user.click(screen.getByRole('button',{name:'Свернуть параметры'}));
  await user.click(screen.getByRole('button',{name:'Изменить условия расчёта'}));
  expect(screen.getByLabelText('Плановый фонд на смену, мин')).toHaveValue('450.5');
  expect(screen.getByLabelText('Причина изменения условий')).toHaveValue('TEST ONLY retained reason');
  expect(screen.getByRole('button',{name:'Сохранить условия новой версией'})).toBeDisabled();
  expect(api.changePolicy).not.toHaveBeenCalled();
});

it.each([new ApiError(408,'TEST ONLY lost response'),new ApiError(503,'TEST ONLY unavailable'),
  new TypeError('TEST ONLY connection lost'),new SyntaxError('TEST ONLY invalid response')])('freezes an uncertain policy attempt (%s) and retries exactly the original body and key',async(failure)=>{
  vi.mocked(api.changePolicy).mockRejectedValueOnce(failure);
  const user=userEvent.setup(),saved=vi.fn();render(<PlanPolicyPanel record={record} mayEdit timezone="UTC" onSaved={saved}/>);
  await user.click(await screen.findByRole('button',{name:'Изменить условия расчёта'}));
  await user.type(screen.getByLabelText('Причина изменения условий'),'TEST ONLY exact attempt');
  await user.click(screen.getByRole('button',{name:'Сохранить условия новой версией'}));
  expect(await screen.findByRole('alert')).toHaveTextContent(failure.message);
  expect(screen.getByLabelText('Причина изменения условий')).toBeDisabled();
  expect(screen.getByLabelText('Способ учёта ёмкости')).toBeDisabled();
  expect(api.changePolicy).toHaveBeenCalledTimes(1);
  await user.click(screen.getByRole('button',{name:'Повторить ту же попытку сохранения'}));
  await waitFor(()=>expect(saved).toHaveBeenCalledWith({...record,revision:4}));
  const calls=vi.mocked(api.changePolicy).mock.calls;
  expect(calls).toHaveLength(2);expect(calls[1]).toEqual(calls[0]);
});

it('does not unlock an unresolved attempt when a later retry loses permission',async()=>{
  vi.mocked(api.changePolicy).mockRejectedValueOnce(new ApiError(408,'TEST ONLY uncertain'))
    .mockRejectedValueOnce(new ApiError(403,'TEST ONLY denied'));
  const user=userEvent.setup();render(<PlanPolicyPanel record={record} mayEdit timezone="UTC" onSaved={vi.fn()}/>);
  await user.click(await screen.findByRole('button',{name:'Изменить условия расчёта'}));
  await user.type(screen.getByLabelText('Причина изменения условий'),'TEST ONLY retained attempt');
  await user.click(screen.getByRole('button',{name:'Сохранить условия новой версией'}));
  await user.click(await screen.findByRole('button',{name:'Повторить ту же попытку сохранения'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('TEST ONLY denied');
  expect(screen.getByLabelText('Причина изменения условий')).toBeDisabled();
  await user.click(screen.getByRole('button',{name:'Повторить ту же попытку сохранения'}));
  await waitFor(()=>expect(api.changePolicy).toHaveBeenCalledTimes(3));
  const calls=vi.mocked(api.changePolicy).mock.calls;
  expect(calls[1]).toEqual(calls[0]);expect(calls[2]).toEqual(calls[0]);
});

it.each([403,422])('keeps fields editable after a definite %s rejection without automatic retries',async(status)=>{
  vi.mocked(api.changePolicy).mockRejectedValueOnce(new ApiError(status,'TEST ONLY definite rejection'));
  const user=userEvent.setup();render(<PlanPolicyPanel record={record} mayEdit timezone="UTC" onSaved={vi.fn()}/>);
  await user.click(await screen.findByRole('button',{name:'Изменить условия расчёта'}));
  await user.type(screen.getByLabelText('Причина изменения условий'),'TEST ONLY preserved input');
  await user.click(screen.getByRole('button',{name:'Сохранить условия новой версией'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('TEST ONLY definite rejection');
  expect(screen.getByLabelText('Причина изменения условий')).toBeEnabled();
  expect(screen.getByLabelText('Причина изменения условий')).toHaveValue('TEST ONLY preserved input');
  expect(screen.queryByRole('button',{name:'Повторить ту же попытку сохранения'})).not.toBeInTheDocument();
  expect(api.changePolicy).toHaveBeenCalledTimes(1);
});

it('sends only one command while a policy save is still in flight',async()=>{
  let finish!:(value:DraftRecord)=>void;
  vi.mocked(api.changePolicy).mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve;}));
  const user=userEvent.setup();render(<PlanPolicyPanel record={record} mayEdit timezone="UTC" onSaved={vi.fn()}/>);
  await user.click(await screen.findByRole('button',{name:'Изменить условия расчёта'}));
  await user.type(screen.getByLabelText('Причина изменения условий'),'TEST ONLY single in-flight request');
  await user.dblClick(screen.getByRole('button',{name:'Сохранить условия новой версией'}));
  expect(api.changePolicy).toHaveBeenCalledTimes(1);
  await act(async()=>{finish({...record,revision:4});});
});

it('retains a pending policy command when a cache refresh cannot read the selected policy',async()=>{
  vi.mocked(api.changePolicy).mockRejectedValueOnce(new ApiError(408,'TEST ONLY pending policy'));
  const user=userEvent.setup();render(<ApiQueryProvider scope="TEST policy lifetime"><PlanPolicyPanel record={record} mayEdit timezone="UTC" onSaved={vi.fn()}/></ApiQueryProvider>);
  await user.click(await screen.findByRole('button',{name:'Изменить условия расчёта'}));
  await user.type(screen.getByLabelText('Причина изменения условий'),'TEST ONLY survive failed read');
  await user.click(screen.getByRole('button',{name:'Сохранить условия новой версией'}));
  await screen.findByRole('button',{name:'Повторить ту же попытку сохранения'});
  vi.mocked(api.policy).mockRejectedValueOnce(new ApiError(503,'TEST ONLY policy refresh unavailable'));
  act(()=>{invalidateApiQueries();window.dispatchEvent(new Event('focus'));});
  await screen.findByText('TEST ONLY policy refresh unavailable');
  expect(screen.getByLabelText('Причина изменения условий')).toHaveValue('TEST ONLY survive failed read');
  expect(screen.getByLabelText('Причина изменения условий')).toBeDisabled();
  await user.click(screen.getByRole('button',{name:'Повторить ту же попытку сохранения'}));
  await waitFor(()=>expect(api.changePolicy).toHaveBeenCalledTimes(2));
  expect(vi.mocked(api.changePolicy).mock.calls[1]).toEqual(vi.mocked(api.changePolicy).mock.calls[0]);
});
