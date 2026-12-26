import {beforeEach,expect,it,vi} from 'vitest';
import {render,screen,within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {MemoryRouter} from 'react-router-dom';
import {ActionCard} from '@/features/assistant/ActionCard';
import {assistantApi as api,type ChatAction} from '@/shared/api/assistant';
const record:ChatAction={action_id:'action',conversation_id:'chat',turn_id:'turn',tool_name:'equipment_edit',arguments:{path:{equipment_id:'equipment'},body:{expected_revision:2,name:'Новый насос',reason:'Проверено инженером'}},payload_sha256:'a'.repeat(64),before_snapshot:{sha256:'b'.repeat(64),preview:{name:'Старый насос'}},explanation:'Изменить название по просьбе инженера',status:'proposed',result:null,expires_at:'2099-01-01T00:00:00Z',created_at:'2026-11-14T00:00:00Z'};
beforeEach(()=>{vi.restoreAllMocks();vi.spyOn(api,'confirm').mockResolvedValue({...record,status:'succeeded'});vi.spyOn(api,'reject').mockResolvedValue({...record,status:'rejected'});});
function show(action=record){const changed=vi.fn();render(<MemoryRouter><ActionCard action={action} title="Изменить оборудование" onChanged={changed}/></MemoryRouter>);return changed;}
it('distinguishes an acknowledged write from a verified postcondition',()=>{
  show({...record,status:'succeeded',result:{data:{revision:3},verification:{status:'unverified',summary:'Нужна проверка состояния данных.'}}});
  expect(screen.getByRole('status')).toHaveTextContent('Действие завершилось. Результат требует проверки');
  expect(screen.queryByText('Выполнено и проверено')).not.toBeInTheDocument();
  expect(screen.queryByRole('button',{name:'Подтвердить и выполнить'})).not.toBeInTheDocument();
});
it('shows exact parameters and requires human consent before confirming the stored hash',async()=>{
  const user=userEvent.setup(),changed=show();expect(screen.getByText('Новый насос')).toBeVisible();
  const button=screen.getByRole('button',{name:'Подтвердить и выполнить'});expect(button).toBeDisabled();expect(api.confirm).not.toHaveBeenCalled();
  await user.click(screen.getByRole('checkbox'));await user.click(button);
  expect(api.confirm).toHaveBeenCalledExactlyOnceWith(record);expect(changed).toHaveBeenCalledOnce();
});
const assignment={
  ...record,tool_name:'task_assign',
  arguments:{path:{task_id:'assignment-task-id'},body:{expected_revision:17,executor_ids:['worker-id-1','worker-id-2'],start_at:'2026-12-01T06:00:00Z',end_at:'2026-12-01T06:45:00Z',reason:'У обоих есть допуск.'}},
  before_snapshot:{sha256:'b'.repeat(64),preview:{task:{title:'Осмотр насосной'}},
    assignment:{taskTitle:'Осмотр насосной',taskCode:'ТО-104',timezone:'Asia/Yekaterinburg',workers:['Тестовый Иван','Тестовая Анна'],crewName:null}},
  explanation:'Старая техническая строка',
};
it('leads with verified workers and site time, leaving exact identifiers in the native disclosure',async()=>{
  const user=userEvent.setup();show(assignment);
  const card=screen.getByRole('region');
  const workers=within(card).getByRole('list',{name:'Исполнители'});
  expect(within(workers).getAllByRole('listitem').map(item=>item.textContent)).toEqual(['Тестовый Иван','Тестовая Анна']);
  expect(within(card).getByText('Осмотр насосной')).toBeVisible();
  expect(within(card).getByText('ТО-104')).toBeVisible();
  expect(within(card).getByText(/1 декабря 2026 г\./)).toBeVisible();
  expect(within(card).getByText(/11:00–11:45/)).toBeVisible();
  expect(within(card).getByText('У обоих есть допуск.')).toBeVisible();
  const raw=within(card).getByText(/worker-id-1/);
  expect(raw.closest('details')).not.toHaveAttribute('open');
  expect(within(card).getByText('Старая техническая строка').closest('details')).not.toHaveAttribute('open');
  await user.click(within(card).getByText('Технические детали'));
  expect(raw.closest('details')).toHaveAttribute('open');
  const button=within(card).getByRole('button',{name:'Подтвердить и выполнить'});
  expect(button).toBeDisabled();
  await user.click(within(card).getByRole('checkbox'));
  await user.click(button);
  expect(api.confirm).toHaveBeenCalledExactlyOnceWith(assignment);
});
it('keeps the saved explanation when an older assignment has no verified worker names',()=>{
  show({...assignment,before_snapshot:{sha256:assignment.before_snapshot.sha256,preview:assignment.before_snapshot.preview}});
  expect(screen.getByText(assignment.explanation)).toBeVisible();
  expect(screen.queryByRole('list',{name:'Исполнители'})).not.toBeInTheDocument();
  expect(screen.getByText(/worker-id-1/).closest('details')).not.toHaveAttribute('open');
});
it('confirms report photos in one explicit click and shows when submission was blocked',async()=>{
  const user=userEvent.setup();
  const action:ChatAction={...record,tool_name:'report_attach_and_submit',
    arguments:{path:{task_id:'task'},body:{expected_revision:2,execution_id:'attempt',photos:[{attachment_id:'photo'}]}},
    explanation:'Наряд — попытка №1.\nСнимок.png — осмотр, после, ракурс: общий.'};
  vi.mocked(api.confirm).mockResolvedValue({...action,status:'succeeded',result:{data:{submission:'draft_incomplete'},
    verification:{status:'confirmed',summary:'Фото сохранены в черновике. Отчёт не отправлен: фактическое окончание.'}}});
  show(action);
  expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
  expect(screen.getByRole('link',{name:'Открыть задание'})).toHaveAttribute('href','/executor/tasks/task');
  await user.click(screen.getByRole('button',{name:'Подтвердить прикрепление и сдачу'}));
  expect(api.confirm).toHaveBeenCalledExactlyOnceWith(action);
  expect(await screen.findByRole('status')).toHaveTextContent('Отчёт не отправлен');
  expect(screen.getByText(/фактическое окончание\./)).toBeVisible();
});
it('rejects without approving and preserves the immutable proposal after an error',async()=>{
  const user=userEvent.setup();vi.mocked(api.confirm).mockRejectedValue(new Error('Данные изменились'));
  show();await user.click(screen.getByRole('checkbox'));await user.click(screen.getByRole('button',{name:'Подтвердить и выполнить'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('Данные изменились');
  await user.click(screen.getByRole('button',{name:'Отклонить'}));expect(api.reject).toHaveBeenCalledWith('action');
});
it('never offers another execution for completed, uncertain or expired proposals',()=>{
  show({...record,status:'uncertain'});expect(screen.queryByRole('button',{name:'Подтвердить и выполнить'})).not.toBeInTheDocument();
  expect(screen.getByText(/Повторное подтверждение не запустит/)).toBeVisible();
});
it('links a verified instruction generation to the exact saved draft without offering approval',()=>{
  show({...record,tool_name:'instruction_generate',arguments:{body:{equipment_id:'asset',operation_id:'operation'}},
    status:'succeeded',result:{data:{document_id:'doc',revision:1,equipment_id:'asset',operation_ids:['operation']},
      verification:{status:'confirmed',summary:'Черновик сохранён и не опубликован.'}}});
  expect(screen.getByRole('link',{name:'Открыть черновик инструкции'})).toHaveAttribute('href',
    '/settings/equipment?equipment=asset&instruction_operation=operation&instruction=doc&instruction_revision=1');
  expect(screen.queryByRole('button',{name:/утвердить/i})).not.toBeInTheDocument();
});
it('shows the complete saved Excel diff before confirmation and opens the resulting revision',async()=>{
  const user=userEvent.setup();
  const action:ChatAction={...record,tool_name:'workbook_instruction_apply',arguments:{body:{reason:'Уточнить текст'}},
    explanation:'Правка создаст только черновик.',
    before_snapshot:{sha256:record.payload_sha256,preview:{changes:{content:{before:'Старый текст.',after:'Новый текст.'}}}}};
  vi.mocked(api.confirm).mockResolvedValue({...action,status:'succeeded',result:{
    data:{document_id:'doc',revision:2,equipment_id:'asset',operation_id:'operation'},
    verification:{status:'confirmed',summary:'Правка сохранена как черновик.'},
  }});
  show(action);
  const diff=screen.getByRole('region',{name:'Предпросмотр правки XLSX'});
  expect(within(diff).getByText('Старый текст.')).toBeVisible();
  expect(within(diff).getByText('Новый текст.')).toBeVisible();
  expect(screen.queryByRole('link',{name:'Открыть черновик инструкции'})).not.toBeInTheDocument();
  await user.click(screen.getByRole('checkbox'));
  await user.click(screen.getByRole('button',{name:'Подтвердить и выполнить'}));
  expect(await screen.findByRole('link',{name:'Открыть черновик инструкции'})).toHaveAttribute('href',
    '/settings/equipment?equipment=asset&instruction_operation=operation&instruction=doc&instruction_revision=2');
});
it('lets the engineer reconcile an uncertain instruction without offering another generation',async()=>{
  const user=userEvent.setup();
  const action:ChatAction={...record,tool_name:'instruction_generate',status:'uncertain'};
  vi.mocked(api.confirm).mockResolvedValue({...action,status:'succeeded',result:{
    data:{document_id:'doc',revision:1,equipment_id:'asset',operation_id:'operation'},
    verification:{status:'confirmed',summary:'Черновик найден.'},
  }});
  show(action);
  expect(screen.queryByRole('button',{name:'Подтвердить и выполнить'})).not.toBeInTheDocument();
  await user.click(screen.getByRole('button',{name:'Проверить, сохранился ли черновик'}));
  expect(api.confirm).toHaveBeenCalledExactlyOnceWith(action);
  expect(await screen.findByText('Черновик найден.')).toBeVisible();
});
it('renders injected HTML as text',()=>{
  show({...record,explanation:'<img src=x onerror=alert(1)>'});
  expect(screen.getByText('<img src=x onerror=alert(1)>')).toBeVisible();expect(document.querySelector('img')).toBeNull();
});
it('collects a protected input only in confirmation and keeps the stored proposal unchanged',async()=>{
  const user=userEvent.setup();const action={...record,tool_name:'profile_email',secret_fields:['current_password'],arguments:{body:{email:'test@example.test',current_password:'__human_secret__'}}};
  show(action);const input=screen.getByLabelText(/Текущий пароль/);expect(input).toHaveAttribute('type','password');
  await user.click(screen.getByRole('checkbox'));expect(screen.getByRole('button',{name:'Подтвердить и выполнить'})).toBeDisabled();
  await user.type(input,'TEST-ONLY-PROTECTED');await user.click(screen.getByRole('button',{name:'Подтвердить и выполнить'}));
  expect(api.confirm).toHaveBeenCalledWith(action,{current_password:'TEST-ONLY-PROTECTED'});
  expect(action.arguments.body.current_password).toBe('__human_secret__');
});
it('links the verified training plan and staff card to their working screens',()=>{
  show({...record,tool_name:'training_plan_change',status:'succeeded',
    arguments:{path:{analysis_id:'analysis'},body:{action:'calculate'}},
    result:{data:{revision:2,analysis_id:'analysis'},verification:{status:'confirmed',summary:'Готово'}}});
  expect(screen.getByRole('link',{name:'Открыть учебный план'})).toHaveAttribute('href',
    '/planning?mode=documents&analysis=analysis&tab=plan&trainingVersion=2');
  show({...record,tool_name:'staff_account_edit',status:'succeeded',
    arguments:{path:{user_id:'worker'},body:{full_name:'Имя'}},
    result:{data:{revision:2},verification:{status:'confirmed',summary:'Готово'}}});
  expect(screen.getAllByRole('link',{name:'Открыть сотрудника'}).at(-1)).toHaveAttribute('href','/settings/workforce?staff=worker');
});
it('labels the delete password and keeps the token out of the visible fields',async()=>{
  const token='a'.repeat(64);
  show({...record,tool_name:'document_analysis_delete',secret_fields:['password'],
    arguments:{path:{analysis_id:'analysis'},body:{expected_revision:4,delete_token:token,password:'__human_secret__'}},
    before_snapshot:{sha256:'b'.repeat(64),preview:{analysis_id:'analysis',delete_token:token}}});
  const input=screen.getByLabelText(/Пароль главного инженера/);
  expect(input).toHaveAttribute('type','password');
  expect(input).toHaveAttribute('autocomplete','current-password');
  expect(screen.getByRole('checkbox')).toBeInTheDocument();
  await userEvent.setup().click(screen.getByText('Технические детали'));
  expect(document.body.textContent).not.toContain(token);
  expect(document.body.textContent).toContain('[скрыто]');
});
it('hides the delete token from the saved result details',async()=>{
  const token='b'.repeat(64);
  show({...record,tool_name:'document_analysis_delete',status:'succeeded',
    arguments:{path:{analysis_id:'analysis'},body:{expected_revision:4}},
    result:{data:{analysis_id:'analysis',deleted:true,delete_token:token},verification:{status:'confirmed',summary:'Удалено.'}}});
  await userEvent.setup().click(screen.getByText('Технические детали'));
  expect(document.body.textContent).not.toContain(token);
  expect(document.body.textContent).toContain('[скрыто]');
});
it('offers result reconciliation for an uncertain staff change',async()=>{
  const user=userEvent.setup();
  const action:ChatAction={...record,tool_name:'staff_credentials_reset',status:'uncertain',
    arguments:{path:{user_id:'worker'},body:{expected_revision:2}}};
  vi.mocked(api.confirm).mockResolvedValue({...action,status:'succeeded',result:{
    data:{revision:3},verification:{status:'confirmed',summary:'Изменение найдено.'}}});
  show(action);
  expect(screen.queryByRole('button',{name:'Подтвердить и выполнить'})).not.toBeInTheDocument();
  await user.click(screen.getByRole('button',{name:'Проверить, сохранилось ли изменение'}));
  expect(api.confirm).toHaveBeenCalledExactlyOnceWith(action);
  expect(await screen.findByText('Изменение найдено.')).toBeVisible();
});
it('links a retried analysis to the new analysis id from the verified result',()=>{
  show({...record,tool_name:'document_analysis_retry',status:'succeeded',
    arguments:{path:{analysis_id:'old-analysis'},body:{expected_revision:3}},
    result:{data:{analysis_id:'new-analysis',revision:1},verification:{status:'confirmed',summary:'Готово'}}});
  expect(screen.getByRole('link',{name:'Открыть документ'})).toHaveAttribute('href',
    '/planning?mode=documents&analysis=new-analysis');
});
