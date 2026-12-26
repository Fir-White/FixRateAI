import {fireEvent,render,screen,waitFor} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {beforeEach,expect,it,vi} from 'vitest';
import {ReminderPanel} from '@/features/planning/ReminderPanel';
import {remindersApi} from '@/shared/api/reminders';
import {ApiError} from '@/shared/api/request';

vi.mock('@/shared/api/reminders',()=>({remindersApi:{read:vi.fn(),save:vi.fn()}}));
const user='11111111-1111-4111-8111-111111111111',sheet='22222222-2222-4222-8222-222222222222';
const initial={settings:{revision:0,enabled:false,recipient_user_id:null,sheet_id:null},context:null,
  recipients:[{user_id:user,full_name:'Главный инженер'}]};
beforeEach(()=>{vi.clearAllMocks();sessionStorage.clear();vi.mocked(remindersApi.read).mockResolvedValue(initial);});
function view(mayWrite=true,componentId?:string) {
  return render(<ReminderPanel scope="user:site:chief" mayWrite={mayWrite} sheetId={sheet} sheetLabel="Апрель · версия 1" componentId={componentId}/>);
}
it('requires explicit recipient, selected sheet and confirmation without enabling defaults',async()=>{
  view();
  const save=await screen.findByRole('button',{name:'Сохранить настройку напоминаний'});
  expect(save).toBeDisabled();
  fireEvent.click(screen.getByLabelText('Включить напоминания'));
  fireEvent.click(screen.getByLabelText('Подтверждаю настройку и получателя напоминаний'));
  expect(save).toBeDisabled();
  await userEvent.selectOptions(screen.getByLabelText('Получатель напоминаний'),user);
  await userEvent.click(screen.getByRole('button',{name:'Выбрать эту ведомость'}));
  expect(save).toBeDisabled(); // Every change invalidates prior confirmation.
  fireEvent.click(screen.getByLabelText('Подтверждаю настройку и получателя напоминаний'));
  vi.mocked(remindersApi.save).mockResolvedValue({...initial,settings:{...initial.settings,enabled:true,revision:1,sheet_id:sheet,recipient_user_id:user}});
  await userEvent.click(save);
  await screen.findByRole('status',{name:'Настройка напоминаний сохранена'});
  expect(remindersApi.save).toHaveBeenCalledWith(undefined,expect.objectContaining({enabled:true,expected_revision:0,sheet_id:sheet,recipient_user_id:user}));
});
it('restores and retries exactly the uncertain settings command after unmount',async()=>{
  const rendered=view();
  await screen.findByRole('button',{name:'Сохранить настройку напоминаний'});
  fireEvent.click(screen.getByLabelText('Включить напоминания'));
  await userEvent.selectOptions(screen.getByLabelText('Получатель напоминаний'),user);
  await userEvent.click(screen.getByRole('button',{name:'Выбрать эту ведомость'}));
  fireEvent.click(screen.getByLabelText('Подтверждаю настройку и получателя напоминаний'));
  vi.mocked(remindersApi.save).mockRejectedValue(new ApiError(408,'Ответ потерян'));
  await userEvent.click(screen.getByRole('button',{name:'Сохранить настройку напоминаний'}));
  await screen.findByRole('button',{name:'Повторить ту же настройку'});
  expect(screen.getByRole('alert')).toHaveTextContent('Ответ потерян');
  const original=structuredClone(vi.mocked(remindersApi.save).mock.calls[0]);
  rendered.unmount();view();
  await userEvent.click(await screen.findByRole('button',{name:'Повторить ту же настройку'}));
  await waitFor(()=>expect(remindersApi.save).toHaveBeenCalledTimes(2));
  expect(vi.mocked(remindersApi.save).mock.calls[1]).toEqual(original);
  expect(screen.getByLabelText('Получатель напоминаний')).toBeDisabled();
});
it('shows director settings without any mutation form',async()=>{
  view(false);await screen.findByText('Напоминания отключены');
  expect(screen.queryByRole('button',{name:'Сохранить настройку напоминаний'})).not.toBeInTheDocument();
  expect(screen.queryByLabelText('Включить напоминания')).not.toBeInTheDocument();
});
it('does not invent a calendar lead, day or end-of-month rule',async()=>{
  const part='33333333-3333-4333-8333-333333333333';
  vi.mocked(remindersApi.read).mockResolvedValue({...initial,settings:{...initial.settings,component_id:part,lead_time_months:null,reminder_day:null},
    estimate:{target_on:null,reminder_on:null,reason:'calendar_anchor_missing'}});
  view(true,part);
  await screen.findByText(/Дата напоминания неизвестна/);
  expect(screen.getByLabelText('Опережение, календарных месяцев')).toHaveValue('');
  expect(screen.getByLabelText('День месяца напоминания')).toHaveValue('');
  expect(screen.getByLabelText('Конец месяца для напоминания')).toHaveValue('');
});
it('explicitly reconciles fresh CAS revision without dropping raw input or rebasing an uncertain attempt',async()=>{
  const rendered=view();
  await screen.findByRole('button',{name:'Сохранить настройку напоминаний'});
  fireEvent.click(screen.getByLabelText('Включить напоминания'));
  await userEvent.selectOptions(screen.getByLabelText('Получатель напоминаний'),user);
  await userEvent.click(screen.getByRole('button',{name:'Выбрать эту ведомость'}));
  fireEvent.click(screen.getByLabelText('Подтверждаю настройку и получателя напоминаний'));
  vi.mocked(remindersApi.save).mockRejectedValueOnce(new ApiError(409,'REVISION_CONFLICT'));
  await userEvent.click(screen.getByRole('button',{name:'Сохранить настройку напоминаний'}));
  await screen.findByRole('alert');
  rendered.unmount();
  vi.mocked(remindersApi.read).mockResolvedValue({...initial,settings:{...initial.settings,revision:1}});
  view();
  await userEvent.click(await screen.findByRole('button',{name:'Перечитать настройку'}));
  await userEvent.click(await screen.findByRole('button',{name:'Согласовать мой ввод с редакцией 1'}));
  expect(screen.getByLabelText('Получатель напоминаний')).toHaveValue(user);
  expect(screen.getByLabelText('Включить напоминания')).toBeChecked();
  expect(screen.getByRole('button',{name:'Сохранить настройку напоминаний'})).toBeDisabled();
  fireEvent.click(screen.getByLabelText('Подтверждаю настройку и получателя напоминаний'));
  vi.mocked(remindersApi.save).mockResolvedValue({...initial,settings:{...initial.settings,revision:2}});
  await userEvent.click(screen.getByRole('button',{name:'Сохранить настройку напоминаний'}));
  await screen.findByRole('status',{name:'Настройка напоминаний сохранена'});
  expect(vi.mocked(remindersApi.save).mock.calls[1][1].expected_revision).toBe(1);
});
